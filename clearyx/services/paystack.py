"""Thin Paystack API client: banks, account resolution, subaccounts, transactions."""
import time

import requests
from flask import current_app

from .. import config

API = 'https://api.paystack.co'
_BANK_LIST_CACHE = {'data': None, 'expires_at': 0}


def is_configured():
    return bool(config.PAYSTACK_SECRET_KEY)


def _headers():
    return {"Authorization": f"Bearer {config.PAYSTACK_SECRET_KEY}", "Content-Type": "application/json"}


def get_banks():
    """Fetch and cache the Nigerian bank list for 1 hour."""
    now = time.time()
    if _BANK_LIST_CACHE['data'] and now < _BANK_LIST_CACHE['expires_at']:
        return _BANK_LIST_CACHE['data']
    if not is_configured():
        return []
    try:
        resp = requests.get(f'{API}/bank', params={'country': 'nigeria'}, headers=_headers(), timeout=10)
        if resp.status_code == 200:
            banks = resp.json().get('data', [])
            _BANK_LIST_CACHE.update(data=banks, expires_at=now + 3600)
            return banks
    except Exception as e:
        current_app.logger.error(f"Failed to fetch Paystack banks: {e}")
    return []


def resolve_bank_code(bank_name):
    """Find the Paystack bank code matching bank_name (exact, then fuzzy)."""
    if not bank_name:
        return None
    target = bank_name.strip().lower()
    banks = get_banks()
    for b in banks:
        if b.get('name', '').lower() == target:
            return b.get('code')
    for b in banks:
        name = b.get('name', '').lower()
        if target in name or name in target:
            return b.get('code')
    return None


def resolve_account(account_number, bank_code, timeout=8):
    """Return the account name for a NUBAN at a bank, or (None, error_message)."""
    res = requests.get(f'{API}/bank/resolve', params={'account_number': account_number, 'bank_code': bank_code},
                       headers=_headers(), timeout=timeout)
    data = res.json()
    if res.status_code == 200 and data.get('status'):
        return data['data']['account_name'], None
    return None, data.get('message', 'Account number could not be resolved with this bank')


def create_or_update_subaccount(org_name, bank_name, account_number, existing_code=None):
    """Create or update the org's Paystack subaccount for split settlement. Returns the subaccount code."""
    if not is_configured():
        return existing_code
    bank_code = resolve_bank_code(bank_name)
    if not bank_code:
        return existing_code
    payload = {
        "business_name": org_name,
        "settlement_bank": bank_code,
        "account_number": account_number,
        "percentage_charge": 0.0,
        "description": f"Clearyx Settlement Subaccount for {org_name}",
    }
    try:
        if existing_code:
            resp = requests.put(f"{API}/subaccount/{existing_code}", json=payload, headers=_headers(), timeout=10)
        else:
            resp = requests.post(f"{API}/subaccount", json=payload, headers=_headers(), timeout=10)
        if resp.status_code in (200, 201):
            return resp.json().get('data', {}).get('subaccount_code') or existing_code
    except Exception as e:
        current_app.logger.warning(f"Paystack subaccount sync warning: {e}")
    return existing_code


def initialize_transaction(payload):
    """POST /transaction/initialize. Returns (data, None) or (None, error_message)."""
    try:
        res = requests.post(f'{API}/transaction/initialize', json=payload, headers=_headers(), timeout=12)
        body = res.json()
    except Exception as e:
        current_app.logger.error(f"Paystack initialize failed: {e}")
        return None, 'Could not reach the payment provider. Please try again.'
    if res.status_code == 200 and body.get('status') and body.get('data', {}).get('access_code'):
        return body['data'], None
    current_app.logger.warning(f"Paystack initialize rejected: {body}")
    return None, body.get('message') or 'The payment provider rejected this transaction.'


def verify_transaction(reference):
    """GET /transaction/verify/:reference. Returns (tx_data, None) or (None, (message, http_status))."""
    try:
        res = requests.get(f"{API}/transaction/verify/{reference}", headers=_headers(), timeout=12)
        body = res.json()
    except Exception as e:
        current_app.logger.error(f"Paystack verify request failed: {e}")
        return None, ('Could not reach payment provider for verification', 502)
    data = body.get('data') or {}
    if res.status_code == 200 and data.get('status') == 'success':
        return data, None
    return None, ('Payment has not been completed with Paystack', 400)


def tx_subaccount_code(tx_data):
    sub = (tx_data or {}).get('subaccount') or {}
    if isinstance(sub, dict):
        return (sub.get('subaccount_code') or '').strip() or None
    if isinstance(sub, str):
        return sub.strip() or None
    return None
