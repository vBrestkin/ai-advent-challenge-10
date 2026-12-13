import unittest
from unittest.mock import patch

from hybrid30.router import Request
from hybrid30.transport import Local, authorize_gateway, parse_gateway_body


class GatewayScenarios(unittest.TestCase):
    def test_given_ollama_returns_malformed_success_when_reading_then_explain_error(self):
        client = Local("http://127.0.0.1:11434", "qwen3.5:2b-q4_K_M")
        for invalid in ([], {"done": True, "message": None}):
            with self.subTest(invalid=invalid), patch("hybrid30.transport.request", return_value=invalid):
                with self.assertRaisesRegex(RuntimeError, "Ollama"):
                    client(Request("test"))

    def test_given_model_not_verified_local_when_client_starts_then_reject_it(self):
        with self.assertRaises(ValueError):
            Local("http://127.0.0.1:11434", "external:cloud")

    def test_given_client_payload_claims_public_when_secret_present_then_server_rejects_it(self):
        for text in ("Иван: ivan@example.org", "пароль: синий", "token=abc"):
            with self.subTest(text=text):
                self.assertFalse(authorize_gateway(Request(text, public=True)))

    def test_given_client_payload_sets_public_as_string_when_decoding_then_reject(self):
        with self.assertRaises(ValueError):
            parse_gateway_body(b'{"prompt": "ok", "public": "false"}')

    def test_given_valid_public_payload_when_decoding_then_retain_full_context(self):
        task = parse_gateway_body(b'{"prompt": "ok", "context": "[A] text", "public": true}')
        self.assertEqual(task.context, "[A] text")
        self.assertTrue(authorize_gateway(task))

    def test_given_unknown_gateway_fields_when_decoding_then_reject(self):
        with self.assertRaises(ValueError):
            parse_gateway_body(b'{"prompt": "test", "public": true, "model": "other"}')
