import json
import time
from unittest.mock import Mock

import pytest
import requests

import bili_dynamic_watch as watch

AUTH = {'SESSDATA': 'fixture-auth', 'bili_jct': 'fixture-csrf'}
VISITOR = {'buvid3': 'fixture-visitor'}
ITEM = {'id_str': 'fixture-dynamic'}


@pytest.fixture
def fetch(monkeypatch):
    monkeypatch.setattr(watch, 'anonymous_cookies', Mock(return_value=dict(VISITOR)))
    monkeypatch.setattr(watch, '_ensure_buvid3', Mock())
    once = Mock()
    monkeypatch.setattr(watch, '_fetch_dynamics_once', once)
    return once


def call(cookies=AUTH):
    return watch.fetch_dynamics('123', 'fixture-UA', 5, cookies, {'max_attempts': 3}, limit=50)


def test_anonymous_success_never_sends_authentication(fetch):
    fetch.return_value = [ITEM]
    result = call()
    assert result.fetch_mode == 'anonymous'
    assert fetch.call_count == 1
    assert fetch.call_args.args[3] == VISITOR
    assert fetch.call_args.args[4] == {'max_attempts': 1}
    watch._ensure_buvid3.assert_not_called()


@pytest.mark.parametrize('failure', [watch.RiskControlError('fixture'), requests.Timeout(), RuntimeError('fixture')])
def test_anonymous_error_gets_one_authenticated_fallback(fetch, failure):
    fetch.side_effect = [failure, [ITEM]]
    result = call()
    assert result.fetch_mode == 'cookie_fallback'
    assert fetch.call_count == 2
    assert fetch.call_args_list[0].args[3] == VISITOR
    assert fetch.call_args_list[1].args[3]['SESSDATA'] == AUTH['SESSDATA']
    assert fetch.call_args_list[1].args[4] == {'max_attempts': 3}


def test_empty_anonymous_response_is_verified_even_if_cookie_result_is_empty(fetch):
    fetch.side_effect = [[], []]
    result = call()
    assert result == []
    assert result.fetch_mode == 'cookie_fallback'
    assert result.anonymous_failure == 'empty_response'
    assert fetch.call_count == 2


def test_cookie_failure_propagates_instead_of_becoming_empty_success(fetch):
    fetch.side_effect = [[], watch.AuthExpiredError('fixture')]
    with pytest.raises(watch.AuthExpiredError) as error:
        call()
    assert error.value.fetch_mode == 'cookie_failed'


def test_login_is_optional_when_anonymous_succeeds(fetch):
    fetch.return_value = [ITEM]
    assert call({}).fetch_mode == 'anonymous'
    assert fetch.call_count == 1


def test_unverified_empty_without_login_is_unknown_not_success(fetch):
    fetch.return_value = []
    with pytest.raises(RuntimeError, match='待确认'):
        call({})


def test_repeated_anonymous_rejection_backs_off_only_this_target(fetch):
    fetch.side_effect = [[], [ITEM], [ITEM], [ITEM]]
    assert call().anonymous_failure == 'empty_response'
    assert call().anonymous_failure == 'anonymous_cooldown'
    assert watch.fetch_dynamics('456', 'fixture-UA', 5, AUTH, {}).fetch_mode == 'anonymous'
    assert fetch.call_count == 4


def test_cooldown_does_not_block_anonymous_recovery_when_cookie_fails(fetch):
    fetch.side_effect = [[], [ITEM], watch.AuthExpiredError('fixture'), [ITEM]]
    assert call().fetch_mode == 'cookie_fallback'
    assert call().fetch_mode == 'anonymous'
    assert fetch.call_count == 4


def test_encrypted_login_unavailable_does_not_abort_config(tmp_path, monkeypatch):
    path = tmp_path / 'test-config.yaml'
    path.write_text('cookies_from_secure_store: true\n', encoding='utf-8')
    monkeypatch.setattr(watch, 'CONFIG_PATH', path)
    get_login = Mock(side_effect=OSError('fixture'))
    monkeypatch.setattr(watch.bili_auth, 'dynamic_cookies', get_login)
    cfg = watch.load_config(validate=False, fatal=False)
    assert cfg['cookies'] == {}
    assert cfg['_backup_login_error'] == 'OSError'
    get_login.side_effect = None
    get_login.return_value = AUTH
    watch._load_backup_login(cfg)
    assert cfg['cookies'] == AUTH
    assert '_backup_login_error' not in cfg


def response(body):
    value = Mock(headers={'Content-Type': 'application/json'})
    value.json.return_value = body
    return value


def test_partial_anonymous_pagination_is_discarded_before_fallback(monkeypatch):
    monkeypatch.setattr(watch, 'anonymous_cookies', lambda *a, **kw: dict(VISITOR))
    monkeypatch.setattr(watch, '_get_wbi_keys', lambda *a, **kw: ('a' * 32, 'b' * 32))
    monkeypatch.setattr(watch, '_ensure_buvid3', Mock())
    get = Mock(side_effect=[
        response({'code': 0, 'data': {'items': [{'id_str': 'partial'}], 'has_more': True, 'offset': 'page-2'}}),
        response({'code': -352}),
        response({'code': 0, 'data': {'items': [ITEM], 'has_more': False}}),
    ])
    monkeypatch.setattr(watch, 'http_get', get)
    result = call()
    assert result == [ITEM]
    assert [item.args[2]['offset'] for item in get.call_args_list] == ['', 'page-2', '']
    assert get.call_args_list[0].kwargs['session'] is not get.call_args_list[2].kwargs['session']


def test_visitor_cache_cannot_leak_login_cookie():
    watch.ANONYMOUS_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    watch.ANONYMOUS_CACHE_PATH.write_text(json.dumps({'ua': 'fixture-UA',
        'expires_at': time.time() + 1000, 'cookies': dict(VISITOR, **AUTH)}))
    assert watch.anonymous_cookies('fixture-UA', 5) == VISITOR


@pytest.mark.parametrize('ticket_fails', [False, True])
def test_visitor_initialization_is_cached_and_never_sends_login(monkeypatch, ticket_fails):
    session = Mock()
    session.__enter__ = Mock(return_value=session)
    session.__exit__ = Mock(return_value=False)
    session.get.return_value = response({'code': 0, 'data': {'b_3': 'visitor-3', 'b_4': 'visitor/4'}})
    if ticket_fails:
        session.post.side_effect = requests.Timeout()
    else:
        session.post.return_value = response({'code': 0, 'data': {
            'ticket': 'fixture-ticket', 'created_at': int(time.time()), 'ttl': 3600}})
    factory = Mock(return_value=session)
    monkeypatch.setattr(watch.requests, 'Session', factory)
    first = watch.anonymous_cookies('fixture-UA', 5)
    assert first['buvid3'] == 'visitor-3'
    assert first['buvid4'] == 'visitor%2F4'
    assert not (set(first) & set(AUTH))
    assert ('bili_ticket' in first) is not ticket_fails
    assert 'cookies' not in session.get.call_args.kwargs
    assert 'cookies' not in session.post.call_args.kwargs
    assert watch.anonymous_cookies('fixture-UA', 5) == first
    factory.assert_called_once()


def test_missing_data_is_not_a_valid_empty_list():
    with pytest.raises(RuntimeError, match='缺少动态列表'):
        watch._parse_feed_response(response({'code': 0}))


def test_anonymous_round_reuses_recent_login_validation(monkeypatch):
    revision = [1, 2]
    monkeypatch.setattr(watch, '_config_revision', lambda path: tuple(revision))
    watch._save_json(watch.HEALTH_PATH, {'login_state': {'ok': True,
        'checked_at_ts': time.time(), 'credential_revision': revision}})
    check = Mock(return_value={'ok': True, 'checked_at_ts': time.time(), 'error_type': ''})
    monkeypatch.setattr(watch, 'check_login_state', check)
    cfg = {'cookies': AUTH}
    state = watch.login_state_for_cycle(cfg, {'targets': {'123': {'fetch_mode': 'anonymous'}}})
    assert state['cached'] is True
    check.assert_not_called()
    state = watch.login_state_for_cycle(cfg, {'targets': {'123': {'fetch_mode': 'cookie_fallback'}}})
    assert state['cached'] is False
    check.assert_called_once()


def test_missing_optional_login_does_not_issue_nav_request(monkeypatch):
    check = Mock()
    monkeypatch.setattr(watch, 'check_login_state', check)
    assert watch.login_state_for_cycle({}, {'targets': {'123': {'fetch_mode': 'anonymous'}}}) is None
    check.assert_not_called()
