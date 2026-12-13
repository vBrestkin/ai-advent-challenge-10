import json
import unittest

from hybrid30.router import CloudUnavailable, Request, route, window


def answer(text, *sources):
    return json.dumps({"answer": text, "sources": sources})


class RoutingScenarios(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.local_text = answer("42")
        self.cloud_text = answer("42", "A", "B")

    def local(self, request):
        self.calls.append(("local", request))
        return self.local_text

    def cloud(self, request):
        self.calls.append(("cloud", request))
        return self.cloud_text, {"cost_rub": "0.001"}

    def test_given_valid_local_answer_when_public_then_no_cloud_request(self):
        request = Request("Сколько?", public=True, integer=True)
        result = route(request, self.local, self.cloud)
        self.assertEqual((result.mode, result.answer), ("local", "42"))
        self.assertEqual([x[0] for x in self.calls], ["local"])

    def test_given_integer_json_when_local_knows_answer_then_return_canonical_number(self):
        self.local_text = '{"answer":42,"sources":[]}'
        result = route(Request("Сколько?", public=True, integer=True), self.local, self.cloud)
        self.assertEqual((result.mode, result.answer), ("local", "42"))

    def test_given_bracketed_references_when_checking_then_accept_supplied_ids(self):
        self.local_text = answer("42", "[A]", "[B]")
        request = Request("Сколько?", context="[A] 40\n[B] 2", public=True, verified=True)
        result = route(request, self.local, self.cloud)
        self.assertEqual((result.mode, result.answer), ("local", "42"))

    def test_given_invalid_local_answer_when_public_then_ask_proxy_after_local(self):
        self.local_text = answer("сорок два")
        result = route(Request("Сколько?", public=True, integer=True), self.local, self.cloud)
        self.assertEqual((result.mode, result.answer, result.sent), ("cloud", "42", True))
        self.assertEqual([x[0] for x in self.calls], ["local", "cloud"])

    def test_given_private_request_when_validation_fails_then_keep_it_local(self):
        self.local_text = "invalid"
        result = route(Request("Цена секретной заявки", integer=True), self.local, self.cloud)
        self.assertEqual(result.mode, "private")
        self.assertFalse(result.sent)
        self.assertEqual([x[0] for x in self.calls], ["local"])

    def test_given_public_flag_when_contact_present_then_keep_it_local(self):
        self.local_text = "invalid"
        result = route(Request("a@example.org", public=True), self.local, self.cloud)
        self.assertEqual(result.mode, "private")
        self.assertEqual([x[0] for x in self.calls], ["local"])

    def test_given_truncated_local_context_when_cloud_allowed_then_send_complete_context(self):
        request = Request("Сколько?", context="Начало" + "0" * 2800 + "Конец", public=True)
        result = route(request, self.local, self.cloud)
        self.assertEqual(result.mode, "cloud")
        self.assertEqual(self.calls[0][1].context, window(request).context)
        self.assertEqual(self.calls[1][1].context, request.context)

    def test_given_unknown_sources_when_shape_is_valid_then_request_verified_sources(self):
        self.local_text = answer("42", "C", "D")
        request = Request("Обоснуй", context="[A] 40\n[B] 2", public=True, verified=True)
        result = route(request, self.local, self.cloud)
        self.assertEqual((result.mode, result.reason), ("cloud", "проверка ссылок"))

    def test_given_offline_mode_when_local_reply_incomplete_then_only_use_local(self):
        request = Request("Сколько?", public=True, context="x" * 3000)
        result = route(request, self.local, self.cloud, offline=True)
        self.assertEqual((result.mode, result.answer), ("offline", "42"))
        self.assertFalse(result.sent)
        self.assertEqual([x[0] for x in self.calls], ["local"])

    def test_given_paid_proxy_failure_when_provider_has_usage_then_account_for_it(self):
        def blocked(_):
            raise CloudUnavailable("неполный ответ", attempted=True, usage={"cost_rub": "0.001"})

        result = route(Request("Сколько?", public=True, context="x" * 3000), self.local, blocked)
        self.assertEqual((result.mode, result.sent), ("review", True))
        self.assertEqual(result.usage["cost_rub"], "0.001")

    def test_given_transport_failure_when_proxy_asked_then_show_local_fallback(self):
        def blocked(_):
            raise CloudUnavailable("сеть недоступна", attempted=False)

        result = route(Request("Сколько?", public=True, context="x" * 3000), self.local, blocked)
        self.assertEqual((result.mode, result.answer, result.sent), ("offline", "42", False))

    def test_given_invalid_cloud_payload_after_proxy_then_mark_review_and_account_usage(self):
        self.local_text = "invalid"
        self.cloud_text = answer("сорок два")
        result = route(Request("Сколько?", public=True, integer=True), self.local, self.cloud)
        self.assertEqual(result.mode, "review")
        self.assertTrue(result.sent)
        self.assertEqual(result.usage["cost_rub"], "0.001")

    def test_given_local_model_failure_when_public_then_recover_using_cloud(self):
        def missing(_):
            raise RuntimeError("model not found")

        result = route(Request("Сколько?", public=True), missing, self.cloud)
        self.assertEqual((result.mode, result.answer, result.sent), ("cloud", "42", True))
