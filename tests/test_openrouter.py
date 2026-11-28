from brood.llm import OpenRouter
from brood.sprites_adapter import Gateway


def test_openrouter_uses_discovered_connector_api_usage_path():
    seen=[]
    def transport(method,url,data,headers):
        seen.append((url,headers,data))
        return {"choices":[{"message":{"content":"OK"}}],"usage":{"total_tokens":5,"cost":.00001}}
    model=OpenRouter(Gateway("https://api.sprites.dev/v1/gateway/openrouter/connection",transport),"openai/gpt-4.1-mini",4)
    result=model.complete([{"role":"user","content":"Hello"}],32)
    assert seen[0][0].endswith("/connection/v1/chat/completions")
    assert "Authorization" not in seen[0][1]
    assert result["tokens"]==5
