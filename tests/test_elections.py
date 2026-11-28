def _election(app, admin, m, **kw):
    payload = {'title': 'Poll', 'require_financial_clearance': False, **kw}
    assert admin.post('/api/admin/elections/create', json=payload).status_code == 201
    with app.app_context():
        el = m.Election.query.order_by(m.Election.id.desc()).first()
        el_id = el.id
    admin.post(f'/api/admin/elections/{el_id}/candidate', json={'position': 'President', 'full_name': 'Cand A'})
    with app.app_context():
        return el_id, m.ElectionCandidate.query.filter_by(election_id=el_id).first().id


def test_vote_once(app, org, member, m):
    admin, _ = org
    mc, _ = member
    el_id, cand = _election(app, admin, m)
    assert mc.post('/api/members/elections/vote', json={'election_id': el_id, 'candidate_id': cand}).status_code == 201
    assert mc.post('/api/members/elections/vote', json={'election_id': el_id, 'candidate_id': cand}).status_code == 400


def test_voting_window(app, org, member, m):
    admin, _ = org
    mc, _ = member
    el_id, cand = _election(app, admin, m, starts_at='2099-01-01T09:00')
    r = mc.post('/api/members/elections/vote', json={'election_id': el_id, 'candidate_id': cand})
    assert r.status_code == 400 and 'not started' in r.get_json()['error']
    assert admin.post('/api/admin/elections/create', json={'title': 'Bad', 'starts_at': '2030-01-02T09:00', 'ends_at': '2030-01-01T09:00'}).status_code == 400


def test_sealed_results(app, org, member, m):
    admin, _ = org
    mc, _ = member
    el_id, _ = _election(app, admin, m, hide_live_results=True)
    assert mc.get(f'/api/election/{el_id}/results').get_json()['results'][0]['votes'] is None
    assert admin.get(f'/api/election/{el_id}/results').get_json()['results'][0]['votes'] == 0


def test_clearance_gate(app, org, member, m):
    admin, ref = org
    mc, _ = member
    admin.post('/api/admin/dues/create', json={'title': 'D', 'description': 'd', 'amount': 100})
    el_id, cand = _election(app, admin, m, require_financial_clearance=True)
    r = mc.post('/api/members/elections/vote', json={'election_id': el_id, 'candidate_id': cand})
    assert r.status_code == 403
