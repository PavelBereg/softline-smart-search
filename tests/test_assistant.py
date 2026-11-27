import json
from threading import Lock
from unittest import TestCase
from unittest.mock import Mock

from smart_search.assistant import CatalogAssistant


class CatalogAssistantTests(TestCase):
    def setUp(self):
        self.engine = Mock(snapshot="2026-11-25 14:12")
        self.agent = CatalogAssistant(self.engine, Lock())
        self.agent.ollama = Mock()
        self.agent.tool_agent = Mock(return_value=None)
        self.context = {"query": "сервер 2U до 2 млн", "visible": ["467607", "482071"],
                        "selected": "467607"}
        self.engine.products_for_skus.return_value = {
            "467607": {"sku": "467607", "title": "Rack-сервер DEPO Storm", "display_title": "DEPO Storm",
                       "display_category": "Стоечный сервер", "highlights": ["Высота 2U"],
                       "price": 1_143_183, "currency": "RUB"},
            "482071": {"sku": "482071", "title": "Сервер Supermicro", "price": 1_021_353, "currency": "RUB"},
        }

    def set_route(self, route, answer=""):
        self.agent.ollama.return_value = {"content": json.dumps({"route": route, "answer": answer})}

    def test_conversation_with_catalog_context_uses_no_product_tools(self):
        answer = "Рад, что помог!"
        self.set_route("conversation", answer)

        result = self.agent.reply({"message": "О, благодарю, выручили!", "context": self.context,
                                   "history": [{"question": "Сколько стоит первый?", "skus": ["467607"]}]})

        self.assertEqual(result["answer"], answer)
        self.assertEqual(result["products"], [])
        self.assertEqual(result["tools"], [])
        self.agent.ollama.assert_called_once()
        call = self.agent.ollama.call_args
        self.assertNotIn("tools", call.kwargs)
        self.assertTrue(json.loads(call.args[1][-1]["content"])["has_product_context"])
        self.assertNotIn("467607", call.args[1][-1]["content"])
        self.engine.products_for_skus.assert_not_called()
        self.agent.tool_agent.assert_not_called()

    def test_greeting_with_product_question_preserves_reference(self):
        self.agent.ollama.return_value = {"content": '```json\n{"route":"catalog","answer":""}\n```'}

        result = self.agent.reply({"message": "Привет, сколько стоит второй?", "context": self.context})

        self.assertEqual([item["sku"] for item in result["products"]], ["482071"])
        self.assertIn("Цена —", result["answer"])
        self.engine.products_for_skus.assert_called_once_with(["467607", "482071"])
        self.agent.tool_agent.assert_called()

    def test_product_button_uses_selected_product_and_shopsafe_details(self):
        result = self.agent.reply({"message": "Расскажите об этом товаре", "action": "product_overview",
                                   "context": self.context})

        self.assertEqual([item["sku"] for item in result["products"]], ["467607"])
        self.assertEqual(result["tools"], ["get_product"])
        self.assertIn("DEPO Storm — стоечный сервер", result["answer"])
        self.assertIn("Высота 2U", result["answer"])
        self.assertNotIn("Rack", result["answer"])
        self.agent.ollama.assert_not_called()

    def test_router_failure_keeps_freeform_message_out_of_catalog(self):
        self.agent.ollama.side_effect = TimeoutError

        result = self.agent.reply({"message": "Добрый вечер", "context": self.context})

        self.assertEqual(result["products"], [])
        self.assertEqual(result["tools"], [])
        self.engine.products_for_skus.assert_not_called()
