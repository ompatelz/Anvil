from __future__ import annotations

import unittest

from langchain_openai import ChatOpenAI

from anvil.langchain_model import LangChainModel


class OpenAIAdapterTests(unittest.TestCase):
    def test_constructs_provider_adapter_without_network_call(self) -> None:
        chat_model = ChatOpenAI(
            model="anvil-ci-placeholder",
            api_key="not-a-real-key",
            base_url="http://127.0.0.1/v1",
            timeout=1,
            max_retries=0,
        )
        adapter = LangChainModel(chat_model, model_name="openai/anvil-ci-placeholder")

        self.assertEqual("openai/anvil-ci-placeholder", adapter.model_name)
        self.assertTrue(callable(chat_model.bind_tools))


if __name__ == "__main__":
    unittest.main()
