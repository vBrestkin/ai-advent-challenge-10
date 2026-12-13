"""Select a cloud route while reusing Week 5's budgeted HTTP client."""

CLOUD_MODEL = "mistralai/mistral-small-2603"
CLOUD_PROVIDER = "mistral/zdr"


def cloud_backend(model, provider):
    from rag22 import llm

    original_model, original_provider = llm.MODEL, llm.PROVIDER
    llm.MODEL, llm.PROVIDER = model, provider
    try:
        return llm.GPT.from_env()
    finally:
        llm.MODEL, llm.PROVIDER = original_model, original_provider
