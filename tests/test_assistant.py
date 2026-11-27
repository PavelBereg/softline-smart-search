import json
from threading import Lock
from time import monotonic
from unittest import TestCase
from unittest.mock import Mock

from smart_search.assistant import CatalogAssistant, catalog_search_text
from smart_search.query import interpret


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

    def test_details_select_only_supported_requested_facts(self):
        item = self.engine.products_for_skus.return_value["467607"]
        item.update(kind="server", description="Rackmount, Aspeed AST2500, LAN 10 Гбит/с, SSD 480GB",
                    highlights=["Высота 2U", "SSD на 480 ГБ"])
        self.agent.ollama.return_value = {"content": '{"facts":[2,2,99],"complete":true}'}

        result = self.agent.product_answer(self.agent.model, "Какой объём SSD?", item, monotonic() + 5)

        self.assertEqual(result, "DEPO Storm\n• SSD на 480 ГБ")
        candidates = json.loads(self.agent.ollama.call_args.args[1][-1]["content"])["facts"]
        self.assertNotIn("Aspeed AST2500", candidates.values())

    def test_details_can_state_that_catalog_does_not_answer_question(self):
        self.agent.ollama.return_value = {"content": '{"facts":[],"complete":false}'}
        item = self.engine.products_for_skus.return_value["467607"]

        result = self.agent.product_answer(self.agent.model, "Сколько сетевых портов?", item, monotonic() + 5)

        self.assertIn("В карточке нет ответа", result)
        self.assertNotIn("Высота", result)

    def test_farewell_closes_chat_without_catalog(self):
        self.set_route("farewell", "До свидания!")

        result = self.agent.reply({"message": "Спасибо, до свидания!", "context": self.context})

        self.assertEqual(result["conversation_action"], "close")
        self.assertEqual(result["products"], [])
        self.engine.products_for_skus.assert_not_called()

    def test_ambiguous_reference_does_not_pick_a_random_product(self):
        self.set_route("catalog")

        result = self.agent.reply({"message": "Какой объём SSD у этого сервера?",
                                   "context": {"visible": self.context["visible"]}})

        self.assertIn("напишите его модель", result["answer"])
        self.assertEqual(result["products"], [])
        self.engine.products_for_skus.assert_not_called()

    def test_open_conversation_receives_both_sides_and_can_answer_with_numbers(self):
        self.set_route("conversation", "Получится 51.")

        result = self.agent.reply({"message": "Теперь умножь результат на три", "history": [
            {"question": "Сколько будет 10 плюс 7?", "answer": "Получится 17."},
        ]})

        self.assertEqual(result["answer"], "Получится 51.")
        messages = self.agent.ollama.call_args.args[1]
        self.assertEqual(json.loads(messages[-1]["content"])["dialogue"], [
            {"user": "Сколько будет 10 плюс 7?", "assistant": "Получится 17."},
        ])

    def test_guidance_recommends_only_a_matching_product_with_catalog_facts(self):
        item = self.engine.products_for_skus.return_value["467607"]
        options = [dict(item, role="alternative", sku="438239"), dict(item, role="direct")]
        self.agent.ollama.return_value = {"content": '{"choice":1,"facts":[1,99],"follow_up":""}'}

        answer, sku = self.agent.guide_choice(self.agent.model, "Подбери 2U", [], options, monotonic() + 5)

        self.assertEqual(sku, "467607")
        self.assertIn("Высота 2U", answer)
        self.assertIn("DEPO Storm", answer)

    def test_followup_uses_recommended_sku_instead_of_the_first_visible_product(self):
        self.agent.ollama.side_effect = [
            {"content": '{"route":"recommended_details","answer":""}'},
            {"content": '{"facts":[1],"complete":true}'},
        ]
        self.engine.products_for_skus.return_value["482071"]["highlights"] = ["128 ГБ оперативной памяти"]

        result = self.agent.reply({"message": "А сколько памяти у рекомендованного?", "context": self.context,
                                   "history": [{"skus": self.context["visible"], "recommended_sku": "482071"}]})

        self.assertEqual([item["sku"] for item in result["products"]], ["482071"])
        self.assertIn("128 ГБ", result["answer"])
        self.engine.products_for_skus.assert_called_once_with(["482071"])

    def test_installation_in_a_rack_keeps_only_the_server_category(self):
        result = interpret("сервер в стойку 2U до 2 млн рублей", lambda word: True, {})

        self.assertEqual((result.kind, result.rack_height, result.max_price), ("server", 2, 200_000_000))
        self.assertEqual(result.focus, ())
        parts = interpret("стойка для сервера", lambda word: True, {})
        self.assertEqual(parts.kind, "server_part")

    def test_price_preference_does_not_become_a_search_keyword(self):
        query = catalog_search_text("сервер в стойку, бюджет подешевле 2u до 2 млн рублей")

        result = interpret(query, lambda word: True, {})
        self.assertEqual((result.kind, result.rack_height, result.max_price), ("server", 2, 200_000_000))
        self.assertEqual(result.focus, ())

    def test_new_search_with_no_recommendation_clears_the_previous_choice(self):
        self.set_route("recommended_details")

        result = self.agent.reply({"message": "Сколько памяти у рекомендованной модели?", "history": [
            {"query": "сервер до 2 млн", "skus": ["482071"], "recommended_sku": "482071"},
            {"query": "сервер до 1 млн", "skus": ["482071"]},
        ]})

        self.assertEqual(result["products"], [])
        self.engine.products_for_skus.assert_not_called()
