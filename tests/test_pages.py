import pytest

PUBLIC_PAGES = ['/', '/login', '/members/login', '/members/signup', '/forgot-password', '/terms', '/privacy',
                '/super/login', '/super/signup', '/verify/CLX-REC-NOPE', '/healthz']


@pytest.mark.parametrize('path', PUBLIC_PAGES)
def test_public_pages_render(client, path):
    assert client.get(path).status_code == 200


ADMIN_PAGES = ['/dashboard', '/admin/members', '/admin/dues', '/admin/messages', '/admin/elections',
               '/admin/export/payments.csv', '/admin/export/expenses.csv', '/admin/export/members-standing.csv']


@pytest.mark.parametrize('path', ADMIN_PAGES)
def test_admin_pages_render(org, path):
    admin, _ = org
    assert admin.get(path).status_code == 200


def test_member_pages_render(org, member):
    _, ref = org
    mc, _ = member
    for path in ['/members/dashboard', f'/members/pay-dues/{ref}', f'/members/elections/{ref}', '/members/contact-admin']:
        assert mc.get(path).status_code == 200, path


def test_anonymous_redirected_from_dashboards(client):
    assert client.get('/dashboard').status_code == 302
    assert client.get('/members/dashboard').status_code == 302
    assert client.get('/super/dashboard').status_code == 302


def test_security_headers(org):
    admin, _ = org
    r = admin.get('/dashboard')
    assert r.headers['Cache-Control'] == 'no-store'
    assert r.headers['X-Content-Type-Options'] == 'nosniff'
    assert 'Content-Security-Policy' in r.headers


def test_branded_404_page(client):
    r = client.get('/no-such-page')
    assert r.status_code == 404
    assert b'We could not find that page' in r.data and b'Clearyx' in r.data


def test_api_errors_stay_json(client):
    r = client.get('/api/no-such-endpoint')
    assert r.status_code == 404 and r.is_json


def test_unexpected_error_renders_500_page(app, client, monkeypatch):
    def boom():
        raise RuntimeError('kaboom')
    app.view_functions['public.terms_page'] = boom
    try:
        r = client.get('/terms')
    finally:
        from clearyx.blueprints import public
        app.view_functions['public.terms_page'] = public.terms_page
    assert r.status_code == 500 and b'something went wrong on our side' in r.data


def test_email_template_is_structured():
    from clearyx.services.email import _build_branded_html_email
    html = _build_branded_html_email('Receipt', 'Hello A,\n\n' + '-' * 40 + '\nRECEIPT ID: CLX-REC-1\nTotal Paid: ₦300.00\n' + '-' * 40 + '\n\nhttps://example.com/verify/CLX-REC-1\n')
    assert 'Receipt id' in html and 'Open in Clearyx' in html and '#F5F2EA' in html and '>-<' not in html
