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
