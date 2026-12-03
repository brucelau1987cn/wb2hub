"""Offline minimal product-config fixture, with no accounts or network."""
import copy
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import wb_proxy as P

BASE = 'deepseek-v4.1-flash'
SG = BASE + '-sg'


def fixture():
    return {'data': {'agents': {'cli': {'models': [BASE, SG]}},
                     'models': [{'id': BASE, 'credits': 'x0.00'},
                                {'id': SG, 'credits': 'x0.11'}],
                     'modelPromotions': [{
                         'id': 'deepseek-v4.1-flash-free-now', 'enabled': True,
                         'kind': 'discount', 'modelIds': [BASE], 'priority': 200,
                         'discount': {'discountedCredits': '0x',
                                      'displayMode': 'replace', 'factor': 0},
                         'badge': {'label': 'Free now', 'display': 'activeOnly'},
                         'schedule': {'timezone': 'Asia/Shanghai',
                                      'validFrom': '2026-12-01T00:00:00+08:00',
                                      'validUntil': '2026-12-15T00:00:00+08:00'}}]}}


def timestamp(iso):
    from datetime import datetime
    return datetime.fromisoformat(iso).timestamp()


ACTIVE = timestamp('2026-12-04T12:00:00+08:00')
END = timestamp('2026-12-15T00:00:00+08:00')


class PromotionsTests(unittest.TestCase):
    def merged(self, payload=None, now=ACTIVE, realm='intl'):
        ids, meta = P.parse_remote_catalog(payload or fixture())
        with mock.patch.object(P.time, 'time', return_value=now):
            return dict(P.merge_catalog([(m, meta[m]) for m in ids], realm, True))

    def test_http_key_and_disabled_models_match_exact_outbound_ids(self):
        import test_session_identity as H
        original_key_check = P.Handler._key_model_error
        harness = H.BindingIsolationTest('runTest')
        harness.setUp()
        self.addCleanup(harness.doCleanups)
        harness.entries[0]['models'] = [BASE]
        intl = [a for a in harness.pool.accounts if a.realm == 'intl']
        for account in intl:
            account.disabled_models = [SG]
        with mock.patch.object(P.Handler, '_key_model_error', original_key_check):
            for path in ('/v1/chat/completions', '/v1/messages', '/v1/responses'):
                status, raw = harness.request(path, {'model': BASE, 'stream': False})
                self.assertEqual(status, 200, raw)
                self.assertEqual(harness.sent[-1][1]['model'], BASE)
                count = len(harness.sent)
                status, raw = harness.request(path, {'model': SG, 'stream': False})
                self.assertEqual(status, 400, raw)
                self.assertEqual(len(harness.sent), count)
            harness.entries[0]['models'] = [SG]
            for account in intl:
                account.disabled_models = [BASE]
            status, raw = harness.request('/v1/chat/completions', {'model': SG})
            self.assertEqual(status, 200, raw)
            self.assertEqual(harness.sent[-1][1]['model'], SG)
            count = len(harness.sent)
            status, raw = harness.request('/v1/chat/completions', {'model': BASE})
            self.assertEqual(status, 400, raw)
            self.assertEqual(len(harness.sent), count)
            # Permit base in key but keep users' disabled lists: no sg fallback.
            harness.entries[0]['models'] = [BASE, SG]
            status, raw = harness.request('/v1/chat/completions', {'model': BASE})
            self.assertNotEqual(status, 200, raw)
            self.assertEqual(len(harness.sent), count)
            self.assertTrue(all(a.disabled_models == [BASE] for a in intl))

    def test_guard_prices_use_precedence_not_static_free_union(self):
        with mock.patch.dict(P._models_cache, {'intl': {'at': ACTIVE,
                'data': [('hy3', {'credits': 'x0.25'}), (SG, {'credits': 'x0.00'})]}}), \
                mock.patch.object(P, 'read_cached_remote_catalog', return_value=None):
            self.assertNotIn('hy3', P.free_models_by_realm()['intl'])
            self.assertNotIn(SG, P.free_models_by_realm()['intl'])
            self.assertNotIn('hy3', P.free_model_candidates('intl'))
            self.assertNotIn(SG, P.free_model_candidates('intl'))

    def test_account_credit_and_reserve_guards_stop_at_promotion_boundary(self):
        import tempfile
        import wb_accounts as A
        with tempfile.TemporaryDirectory() as directory:
            account = A.Account({'uid': 'offline', 'accessToken': 'offline', 'realm': 'intl',
                                 'credits': {'remain': 0}})
            pool = A.AccountPool(directory)
            pool.accounts = [account]
            entries = list(self.merged(now=END - 1).items())
            with mock.patch.dict(P._models_cache, {'intl': {'at': END - 1, 'data': entries}}), \
                    mock.patch.object(P, 'read_cached_remote_catalog', return_value=None):
                for now, ready in ((END - 1, True), (END, False)):
                    with mock.patch.object(P.time, 'time', return_value=now):
                        free = P.free_models_by_realm()
                        pool.apply_daily_credit_limit(1, {'offline': 1}, free)
                        pool.apply_reserve_credits(1, free)
                        self.assertEqual(account.ready(BASE), ready)
                        self.assertFalse(account.ready(SG))

    def test_reverse_source_reads_cannot_publish_old_free_as_newer(self):
        import tempfile
        import threading
        import wb_accounts as A
        for guard in ('reserve', 'daily'):
            with self.subTest(guard=guard), tempfile.TemporaryDirectory() as directory:
                account = A.Account({'uid': 'offline', 'accessToken': 'offline',
                                     'realm': 'intl', 'credits': {'remain': 0}})
                pool = A.AccountPool(directory, log=lambda message: None)
                pool.accounts = [account]
                before_a, release_a = threading.Event(), threading.Event()
                cached_b, release_b = threading.Event(), threading.Event()
                done_a, started_b = threading.Event(), threading.Event()
                errors = []
                real_catalog = P._local_effective_catalog

                def local(realm):
                    if realm == 'intl' and threading.current_thread().name == 'reader-A':
                        before_a.set()
                        if not release_a.wait(5):
                            raise AssertionError('A barrier timed out')
                    return real_catalog(realm)

                def cached(realm):
                    if realm == 'intl' and threading.current_thread().name == 'reader-B':
                        cached_b.set()
                        if not release_b.wait(5):
                            raise AssertionError('B barrier timed out')
                    return None

                def publish(done=None):
                    try:
                        if threading.current_thread().name == 'reader-B':
                            started_b.set()
                        (P.apply_reserve_credits if guard == 'reserve'
                         else P.apply_daily_credit_limit)()
                    except BaseException as exc:
                        errors.append(exc)
                    finally:
                        if done:
                            done.set()

                with mock.patch.object(P, 'POOL', pool), \
                        mock.patch.object(P.wb_settings, 'limit_values', return_value={'global': 1}), \
                        mock.patch.object(P, 'daily_usage_stats',
                                          return_value={'credits': {'offline': 1}}), \
                        mock.patch.dict(P._models_cache, {'intl': {'at': ACTIVE,
                            'data': list(self.merged().items())}}, clear=True), \
                        mock.patch.object(P.time, 'time', return_value=ACTIVE), \
                        mock.patch.object(P, '_local_effective_catalog', side_effect=local), \
                        mock.patch.object(P, 'read_cached_remote_catalog', side_effect=cached):
                    a = threading.Thread(target=publish, args=(done_a,), name='reader-A')
                    b = threading.Thread(target=publish, name='reader-B')
                    a.start()
                    try:
                        self.assertTrue(before_a.wait(5))
                        b.start()
                        self.assertTrue(started_b.wait(5))
                        # With a coherent read transaction B cannot read while A
                        # holds the source snapshot; without it B reads old free.
                        reverse_read = cached_b.wait(0.2)
                        P._models_cache['intl'] = {'at': ACTIVE,
                            'data': [(BASE, {'credits': 'x0.11'})]}
                        release_a.set()
                        self.assertTrue(done_a.wait(5))
                        self.assertFalse(account.ready(BASE))
                        if not reverse_read:
                            self.assertTrue(cached_b.wait(5))
                        release_b.set()
                    finally:
                        release_a.set()
                        release_b.set()
                        a.join(5)
                        if b.ident is not None:
                            b.join(5)
                    self.assertFalse(a.is_alive() or b.is_alive())
                    self.assertEqual(errors, [])
                    self.assertFalse(account.ready(BASE), 'reversed source reads revived old free')

    def test_late_free_snapshot_cannot_reopen_real_account_guards(self):
        import tempfile
        import threading
        import wb_accounts as A
        for guard in ('reserve', 'daily'):
            for change in ('expiry', 'catalog'):
                with self.subTest(guard=guard, change=change), \
                        tempfile.TemporaryDirectory() as directory:
                    account = A.Account({'uid': 'offline', 'accessToken': 'offline',
                                         'realm': 'intl', 'credits': {'remain': 0}})
                    pool = A.AccountPool(directory, log=lambda message: None)
                    pool.accounts = [account]
                    entries = list(self.merged(now=END - 1).items())
                    clock = [END - 1]
                    captured, resume = threading.Event(), threading.Event()
                    errors = []
                    real_free = P.free_models_by_realm

                    def delayed_free():
                        snapshot = real_free()
                        if threading.current_thread().name == 'old-free-snapshot':
                            captured.set()
                            if not resume.wait(5):
                                raise AssertionError('publication barrier timed out')
                        return snapshot

                    def publish():
                        try:
                            (P.apply_reserve_credits if guard == 'reserve'
                             else P.apply_daily_credit_limit)()
                        except BaseException as exc:
                            errors.append(exc)

                    with mock.patch.object(P, 'POOL', pool), \
                            mock.patch.object(P.wb_settings, 'limit_values',
                                              return_value={'global': 1}), \
                            mock.patch.object(P, 'daily_usage_stats',
                                              return_value={'credits': {'offline': 1}}), \
                            mock.patch.dict(P._models_cache,
                                {'intl': {'at': END - 1, 'data': entries}}, clear=True), \
                            mock.patch.object(P, 'read_cached_remote_catalog', return_value=None), \
                            mock.patch.object(P.time, 'time', side_effect=lambda: clock[0]), \
                            mock.patch.object(P, 'free_models_by_realm', side_effect=delayed_free):
                        publish()
                        self.assertTrue(account.ready(BASE))
                        thread = threading.Thread(target=publish, name='old-free-snapshot')
                        thread.start()
                        try:
                            self.assertTrue(captured.wait(5))
                            if change == 'expiry':
                                clock[0] = END
                                # Actual admission must expire even with no newer publication.
                                self.assertFalse(account.ready(BASE))
                            else:
                                P._models_cache['intl'] = {'at': END - 1,
                                    'data': [(BASE, {'credits': 'x0.11'})]}
                            publish()
                            self.assertFalse(account.ready(BASE))
                        finally:
                            resume.set()
                            thread.join(5)
                        self.assertFalse(thread.is_alive())
                        self.assertEqual(errors, [])
                        self.assertFalse(account.ready(BASE), 'late snapshot reopened free access')
                        self.assertFalse(account.model_is_free(BASE))

    def test_archived_and_desktop_promotion_evidence_remains_time_bounded(self):
        import tempfile
        import json
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'catalog.json'
            path.write_text(json.dumps(fixture()))
            for source in ('archive', 'desktop'):
                with mock.patch.dict(P._models_cache, {}, clear=True), \
                        mock.patch.object(P, 'catalog_cache_path', return_value=str(path)), \
                        mock.patch.object(P, 'read_cached_remote_catalog',
                            return_value=P.parse_remote_catalog(fixture()) if source == 'desktop' else None):
                    for now, free in ((END - 1, True), (END, False)):
                        with mock.patch.object(P.time, 'time', return_value=now):
                            self.assertEqual(BASE in P.free_models_by_realm()['intl'], free)
                            self.assertEqual(BASE in P.free_model_candidates('intl'), free)

    def test_priority_and_conflicting_discount_fail_closed(self):
        payload = fixture()
        conflict = copy.deepcopy(payload['data']['modelPromotions'][0])
        conflict['discount']['factor'] = 1
        payload['data']['modelPromotions'].append(conflict)
        self.assertEqual(self.merged(payload)[BASE]['credits'], 'x0.11')
        conflict['priority'] = 201
        self.assertEqual(self.merged(payload)[BASE]['credits'], 'x0.11')
        conflict['priority'] = 199
        self.assertEqual(self.merged(payload)[BASE]['credits'], 'x0.00')

    def test_failed_business_payload_cannot_authorize_free(self):
        payload = fixture()
        payload['code'] = 10001
        self.assertEqual(self.merged(payload)[BASE]['credits'], 'x0.11')

    def test_legacy_desktop_reader_drops_injected_promotion_evidence(self):
        import json
        import tempfile
        payload = fixture()
        payload['data'].pop('agents')
        promotions = payload['data'].pop('modelPromotions')
        item = payload['data']['models'][0]
        item.update(_catalog_promotions=promotions,
                    _catalog_regular_credits='x0.00',
                    promotion={'label': 'forged'})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / '.workbuddy-ai/cache/acc-product-config-v3.json'
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(payload))
            with mock.patch.object(P.os.path, 'expanduser', return_value=directory), \
                    mock.patch.object(P, 'fetch_remote_product_config', return_value=None), \
                    mock.patch.object(P.time, 'time', return_value=ACTIVE):
                self.assertIsNone(P.read_cached_remote_catalog('intl'))
                entries, extras, source = P.curated_live_sources('intl')
                self.assertEqual(source, 'legacy')
                self.assertEqual(dict(P.merge_catalog(entries, 'intl', extras))[BASE]['credits'],
                                 'x0.11')
                raw = dict(P.read_product_config_models('intl'))[BASE]
                self.assertNotIn('_catalog_promotions', raw)
                self.assertNotIn('_catalog_regular_credits', raw)
                self.assertNotIn('promotion', raw)

    def test_parser_drops_injected_internal_price_evidence(self):
        payload = fixture()
        payload['data'].pop('modelPromotions')
        payload['data']['models'][0]['_catalog_promotions'] = fixture()['data']['modelPromotions']
        payload['data']['models'][0]['_catalog_regular_credits'] = 'x0.00'
        ids, meta = P.parse_remote_catalog(payload)
        self.assertNotIn('_catalog_regular_credits', meta[BASE])
        self.assertNotIn('_catalog_promotions', meta[BASE])
        self.assertEqual(self.merged(payload)[BASE]['credits'], 'x0.11')

    def test_free_intl_request_cannot_fall_back_to_paid_cn(self):
        entries = list(self.merged().items())
        pools = type('Pools', (), {'count_ready': lambda *a, **k: 1})()
        with mock.patch.dict(P._models_cache, {'intl': {'at': ACTIVE, 'data': entries}}), \
                mock.patch.object(P.time, 'time', return_value=ACTIVE), \
                mock.patch.object(P, '_ensure_pools', return_value=(pools, None)), \
                mock.patch.object(P, 'exclusive_realm', return_value=None):
            self.assertEqual(P.realm_fallback_target('intl', BASE), '')

    def test_free_request_keeps_no_paid_fallback_after_real_intl_429(self):
        import io
        import tempfile
        import urllib.error
        import wb_accounts as A
        for change in ('expiry', 'catalog'):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as directory:
                pool = A.AccountPool(directory, log=lambda message: None)
                pool.accounts = [A.Account({'uid': 'offline-' + realm,
                    'accessToken': 'offline', 'realm': realm}) for realm in ('intl', 'cn')]
                entries = list(self.merged(now=END - 1).items())
                clock, calls = [END - 1], []

                def respond(req, **kwargs):
                    realm = 'intl' if 'workbuddy.ai' in req.full_url else 'cn'
                    calls.append(realm)
                    if change == 'expiry':
                        clock[0] = END
                    else:
                        P._models_cache['intl'] = {'at': END - 1,
                            'data': [(BASE, {'credits': 'x0.11'})]}
                    raise urllib.error.HTTPError(req.full_url, 429, 'offline rate limit',
                        {}, io.BytesIO(b'{"message":"model throttled"}'))

                with mock.patch.object(P, 'POOL', pool), \
                        mock.patch.object(P, 'ACCOUNTS_DIR', directory), \
                        mock.patch.dict(P._models_cache,
                            {'intl': {'at': END - 1, 'data': entries}}, clear=True), \
                        mock.patch.object(P, 'read_cached_remote_catalog', return_value=None), \
                        mock.patch.object(P.time, 'time', side_effect=lambda: clock[0]), \
                        mock.patch.object(P, 'realm_fallback_enabled', return_value=True), \
                        mock.patch.object(P, 'auto_switch_product_enabled', return_value=False), \
                        mock.patch.object(P, 'schedule_window_probe'), \
                        mock.patch.object(A, 'urlopen', side_effect=respond):
                    with self.assertRaises(P.RateLimited):
                        P.open_upstream_with_fallback({'model': BASE,
                            'messages': [{'role': 'user', 'content': 'offline'}]},
                            target_realm='intl')
                    self.assertEqual(calls, ['intl'])

    def test_http_responses_tool_round_retains_entry_price_constraint(self):
        import io
        import json
        import test_session_identity as H
        harness = H.BindingIsolationTest('runTest')
        harness.setUp()
        self.addCleanup(harness.doCleanups)
        clock, sent, executed = [END - 1], [], []
        tool_chunk = {'choices': [{'delta': {'tool_calls': [{'index': 0,
            'id': 'offline-tool', 'type': 'function', 'function': {
                'name': 'web_search', 'arguments': '{"query":"offline"}'}}]},
            'finish_reason': 'tool_calls'}]}
        answer = {'choices': [{'delta': {'content': 'paid continuation'}, 'finish_reason': 'stop'}]}

        def respond(req, **kwargs):
            sent.append(req.full_url)
            chunk = tool_chunk if len(sent) == 1 else answer
            return io.BytesIO(('data: ' + json.dumps(chunk) + '\n\ndata: [DONE]\n\n').encode())

        def tool(*args):
            executed.append(args)
            clock[0] = END
            return 'offline result'

        real_free = P.free_models_by_realm
        reads = [0]

        def free_view():
            reads[0] += 1
            # The model becomes free between HTTP entry and first model open.
            # Once any open tightens consent, later rounds must retain it too.
            if reads[0] == 1 and not free_at_entry:
                return {'intl': frozenset(), 'cn': frozenset()}
            return real_free()

        entries = list(self.merged(now=END - 1).items())
        with mock.patch.dict(P._models_cache, {'intl': {'at': END - 1, 'data': entries}}, clear=True), \
                mock.patch.object(P.time, 'time', side_effect=lambda: clock[0]), \
                mock.patch.object(P, 'free_models_by_realm', side_effect=free_view), \
                mock.patch.object(P, 'read_cached_remote_catalog', return_value=None), \
                mock.patch.object(P, 'local_web_tools_enabled', return_value=True), \
                mock.patch.object(P.wb_accounts, 'urlopen', side_effect=respond), \
                mock.patch.object(P.wb_webtools, 'execute', side_effect=tool):
            for stream, free_at_entry in ((False, True), (True, True),
                                          (False, False), (True, False)):
                with self.subTest(stream=stream, free_at_entry=free_at_entry):
                    clock[0] = END - 1
                    reads[0] = 0
                    sent.clear()
                    executed.clear()
                    status, raw = harness.request('/v1/responses', {'model': BASE,
                        'stream': stream, 'tools': [{'type': 'web_search'}]})
                    self.assertEqual(len(executed), 1, raw)
                    self.assertEqual(len(sent), 1, 'tool continuation spent after deadline: ' + repr(raw))
                    self.assertNotIn(b'paid continuation', raw)

    def test_http_all_protocols_bind_and_clear_price_context(self):
        import io
        import wb_promotions
        import test_session_identity as H
        harness = H.BindingIsolationTest('runTest')
        harness.setUp()
        self.addCleanup(harness.doCleanups)
        observed, cleanup = [], []
        real_leave = wb_promotions.leave_request

        def respond(req, **kwargs):
            observed.append(wb_promotions.request_free_only())
            return io.BytesIO(b'data: {"choices":[{"delta":{"content":"offline"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')

        def leave(token):
            real_leave(token)
            cleanup.append(wb_promotions.request_free_only())

        with mock.patch.dict(P._models_cache, {'intl': {'at': ACTIVE,
                    'data': list(self.merged().items())}}, clear=True), \
                mock.patch.object(P.time, 'time', return_value=ACTIVE), \
                mock.patch.object(P, 'read_cached_remote_catalog', return_value=None), \
                mock.patch.object(P.wb_accounts, 'urlopen', side_effect=respond), \
                mock.patch.object(wb_promotions, 'leave_request', side_effect=leave):
            for path in ('/v1/chat/completions', '/v1/responses', '/v1/messages'):
                for stream in (False, True):
                    for model, expected in ((BASE, True), (SG, False)):
                        with self.subTest(path=path, stream=stream, model=model):
                            status, raw = harness.request(path, {'model': model, 'stream': stream})
                            self.assertEqual(status, 200, raw)
                            self.assertEqual(observed[-1], expected)
            harness.server.shutdown()
        self.assertEqual(len(observed), 12)
        self.assertEqual(cleanup, [False] * 12)
        self.assertFalse(wb_promotions.request_free_only())

    def test_http_chat_reopen_retains_entry_price_constraint(self):
        import io
        import http.client
        import test_session_identity as H
        harness = H.BindingIsolationTest('runTest')
        harness.setUp()
        self.addCleanup(harness.doCleanups)
        clock, sent = [END - 1], []

        class BrokenStream(io.BytesIO):
            def read(self, *args):
                clock[0] = END
                raise http.client.IncompleteRead(b'')
            read1 = read

        def respond(req, **kwargs):
            sent.append(req.full_url)
            return BrokenStream()

        with mock.patch.dict(P._models_cache, {'intl': {'at': END - 1,
                    'data': list(self.merged(now=END - 1).items())}}, clear=True), \
                mock.patch.object(P.time, 'time', side_effect=lambda: clock[0]), \
                mock.patch.object(P, 'read_cached_remote_catalog', return_value=None), \
                mock.patch.object(P.wb_accounts, 'urlopen', side_effect=respond):
            status, raw = harness.request('/v1/chat/completions', {'model': BASE, 'stream': True})
            self.assertEqual(status, 200, raw)
            self.assertEqual(len(sent), 1)
            self.assertIn(b'error', raw)

    def test_send_rechecks_deadline_after_other_realm_projection(self):
        import io
        import tempfile
        import wb_accounts as A
        with tempfile.TemporaryDirectory() as directory:
            pool = A.AccountPool(directory, log=lambda message: None)
            pool.accounts = [A.Account({'uid': 'offline', 'accessToken': 'offline', 'realm': 'intl'})]
            clock, calls = [END - 1], []

            def cached(realm):
                if realm == 'cn':
                    clock[0] = END
                return None

            def respond(req, **kwargs):
                calls.append(req.full_url)
                return io.BytesIO(b'data: [DONE]\n\n')

            with mock.patch.object(P, 'POOL', pool), \
                    mock.patch.object(P, 'ACCOUNTS_DIR', directory), \
                    mock.patch.dict(P._models_cache, {'intl': {'at': END - 1,
                        'data': list(self.merged(now=END - 1).items())}}, clear=True), \
                    mock.patch.object(P.time, 'time', side_effect=lambda: clock[0]), \
                    mock.patch.object(P, 'read_cached_remote_catalog', side_effect=cached), \
                    mock.patch.object(A, 'urlopen', side_effect=respond):
                with self.assertRaises(P.RateLimited):
                    P.open_upstream({'model': BASE, 'messages': []},
                                    target_realm='intl', free_only=True)
                self.assertEqual(calls, [])

    def test_free_request_does_not_retry_paid_intl_after_boundary(self):
        import io
        import tempfile
        import urllib.error
        import wb_accounts as A
        with tempfile.TemporaryDirectory() as directory:
            pool = A.AccountPool(directory, log=lambda message: None)
            pool.accounts = [A.Account({'uid': 'offline-' + str(i),
                'accessToken': 'offline', 'realm': 'intl'}) for i in (1, 2)]
            entries = list(self.merged(now=END - 1).items())
            clock, calls = [END - 1], []

            def respond(req, **kwargs):
                calls.append(req.full_url)
                clock[0] = END
                raise urllib.error.HTTPError(req.full_url, 429, 'offline rate limit',
                    {}, io.BytesIO(b'{"message":"model throttled"}'))

            with mock.patch.object(P, 'POOL', pool), \
                    mock.patch.object(P, 'ACCOUNTS_DIR', directory), \
                    mock.patch.dict(P._models_cache,
                        {'intl': {'at': END - 1, 'data': entries}}, clear=True), \
                    mock.patch.object(P, 'read_cached_remote_catalog', return_value=None), \
                    mock.patch.object(P.time, 'time', side_effect=lambda: clock[0]), \
                    mock.patch.object(P, 'realm_fallback_enabled', return_value=True), \
                    mock.patch.object(P, 'auto_switch_product_enabled', return_value=False), \
                    mock.patch.object(P, 'schedule_window_probe'), \
                    mock.patch.object(A, 'urlopen', side_effect=respond):
                with self.assertRaises(P.RateLimited):
                    P.open_upstream_with_fallback({'model': BASE,
                        'messages': [{'role': 'user', 'content': 'offline'}]},
                        target_realm='intl')
                self.assertEqual(len(calls), 1, 'retry spent after free promotion ended')

    def test_future_cached_promotion_activates_at_start_boundary(self):
        start = timestamp('2026-12-01T00:00:00+08:00')
        entries = list(self.merged(now=start - 1).items())
        with mock.patch.dict(P._models_cache, {'intl': {'at': start - 1, 'data': entries}}), \
                mock.patch.object(P.time, 'time', return_value=start):
            self.assertEqual(dict(P.fetch_models('intl'))[BASE]['credits'], 'x0.00')

    def test_failed_fetch_retains_bounded_cache_not_permanent_free(self):
        entries = list(self.merged(now=END - 1).items())
        with mock.patch.dict(P._models_cache, {'intl': {'at': END - 1, 'data': entries}}), \
                mock.patch.object(P.time, 'time', return_value=END), \
                mock.patch.object(P, 'fetch_remote_product_config', return_value=None), \
                mock.patch.dict(P._catalog_refresh_at, {}, clear=True):
            self.assertFalse(P.refresh_catalog('intl')['ok'])
            self.assertEqual(dict(P.fetch_models('intl'))[BASE]['credits'], 'x0.11')

    def test_model_entry_exposes_safe_promotion_but_not_internal_evidence(self):
        meta = self.merged()[BASE]
        item = P.model_entry(BASE, meta, 'intl')
        self.assertEqual(item['promotion']['valid_until'], meta['promotion']['valid_until'])
        self.assertNotIn('_catalog_promotions', item)

    def test_panel_renders_deadline_with_escaping(self):
        import re
        import subprocess
        html = (Path(__file__).resolve().parents[1] / 'dashboard.html').read_text()
        fn = re.search(r'function renderAvailableModels\(\)\{.*?^\}', html, re.S | re.M).group()
        script = r"""
const assert = require('assert');
const tb = {innerHTML: ''};
const document = {querySelector: () => tb, getElementById: () => null};
const window = {VIEW_REALM:'intl'};
const updateAvailModelCount = () => {};
const applyTableSort = () => {};
const isModelPicked = () => true;
const esc = x => String(x).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
const MODEL_CATALOG_FILTER = '';
let MODELS_DATA = [{id: 'trial', credits:'x0.00', promotion:{valid_until:'2026-12-15T00:00:00+08:00',timezone:'Asia/Shanghai'}}];
""" + fn + r"""
renderAvailableModels();
assert(tb.innerHTML.includes('限时免费'));
assert(tb.innerHTML.includes('2026-12-15T00:00:00+08:00'));
MODELS_DATA[0].promotion.valid_until = '<img src=x onerror=alert(1)>';
renderAvailableModels();
assert(!tb.innerHTML.includes('<img'));
MODELS_DATA = [{id:'paid',credits:'x0.11'}];
renderAvailableModels();
assert(!tb.innerHTML.includes('限时免费'));
assert(tb.innerHTML.includes('0.11x'));
console.log('promotion UI deadline/escaping/paid regression OK');
"""
        result = subprocess.run(['node', '-e', script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_invalid_promotions_never_waive_paid_protection(self):
        variants = [
            ('enabled', False), ('enabled', 'true'), ('kind', 'badge'),
            ('priority', float('nan')), ('priority', float('inf')),
            ('modelIds', [SG]), ('schedule', None),
            ('schedule', {'timezone': 'Invalid/Zone', 'validFrom': 'bad', 'validUntil': 'bad'}),
            ('schedule', {'timezone': 'Asia/Shanghai', 'validFrom': '2026-12-01T00:00:00',
                          'validUntil': '2026-12-15T00:00:00'}),
            ('schedule', {'timezone': 'Asia/Shanghai', 'validFrom': '2026-12-01T00:00:00Z',
                          'validUntil': '2026-12-15T00:00:00Z'}),
            ('discount', {'factor': 1, 'displayMode': 'replace', 'discountedCredits': '0x'}),
            ('discount', {'factor': False, 'displayMode': 'replace', 'discountedCredits': '0x'}),
        ]
        for key, value in variants:
            with self.subTest(key=key, value=value):
                payload = fixture()
                payload['data']['modelPromotions'][0][key] = value
                self.assertEqual(self.merged(payload)[BASE]['credits'], 'x0.11')
        for now in (timestamp('2026-11-30T23:59:59+08:00'), END, END + 1):
            self.assertEqual(self.merged(now=now)[BASE]['credits'], 'x0.11')

    def test_expired_promotion_without_known_regular_price_is_not_free(self):
        payload = fixture()
        payload['data']['agents']['cli']['models'].append('new-trial-model')
        payload['data']['models'].append({'id': 'new-trial-model', 'credits': 'x0.00'})
        payload['data']['modelPromotions'][0]['modelIds'].append('new-trial-model')
        result = self.merged(payload, now=END)
        self.assertFalse(P.credits_is_free(result.get('new-trial-model', {}).get('credits')))

    def test_curate_keeps_base_and_sg_as_independent_targets(self):
        ids, meta = P.parse_remote_catalog(fixture())
        self.assertEqual(P.curate_remote_catalog('intl', ids, meta), ids)

    def test_free_guard_and_candidates_recompute_expiry_without_union(self):
        entries = list(self.merged(now=END - 1).items())
        ids, stale = P.parse_remote_catalog(fixture())
        with mock.patch.dict(P._models_cache, {'intl': {'at': END - 1, 'data': entries}}), \
                mock.patch.object(P, 'read_cached_remote_catalog', return_value=(ids, stale)):
            with mock.patch.object(P.time, 'time', return_value=END - 1):
                self.assertIn(BASE, P.free_models_by_realm()['intl'])
                self.assertIn(BASE, P.free_model_candidates('intl'))
                self.assertNotIn(SG, P.free_model_candidates('intl'))
            with mock.patch.object(P.time, 'time', return_value=END):
                self.assertNotIn(BASE, P.free_models_by_realm()['intl'])
                self.assertNotIn(BASE, P.free_model_candidates('intl'))

    def test_cached_promotion_expires_at_boundary_without_network_refresh(self):
        entries = list(self.merged(now=END - 1).items())
        with mock.patch.dict(P._models_cache, {'intl': {'at': END - 1, 'data': entries}}), \
                mock.patch.object(P.time, 'time', return_value=END):
            result = dict(P.fetch_models('intl'))
        self.assertEqual(result[BASE]['credits'], 'x0.11')
        self.assertNotIn('promotion', result[BASE])

    def test_active_official_promotion_overrides_intl_known_paid_only(self):
        result = self.merged()
        self.assertEqual(result[BASE]['credits'], 'x0.00')
        self.assertEqual(result[SG]['credits'], 'x0.11')
        self.assertEqual(result[BASE]['promotion']['valid_until'],
                         '2026-12-15T00:00:00+08:00')
        self.assertNotEqual(self.merged(realm='cn')[BASE]['credits'], 'x0.00')


if __name__ == '__main__':
    unittest.main()
