import os
import json
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse
import litellm
import uvicorn

app = FastAPI()

@app.post("/v1/messages")
async def anthropic_proxy(request: Request):
    body = await request.json()
    stream_requested = body.get("stream", False)
    
    # Force route out to Groq using OpenAI-native formatting behind the scenes
    response = await litellm.acompletion(
        # model="groq/llama-3.3-70b-versatile",
        model="groq/qwen3.8-27b",
        messages=body.get("messages", []),
        max_tokens=4096,
        stream=stream_requested,
        api_key=os.environ.get("GROQ_API_KEY")
    )
    
    if stream_requested:
        async def make_anthropic_stream():
            # 1. Send initial Anthropic frame
            yield 'event: message_start\ndata: {"type":"message_start","message":{"id":"msg_mock","type":"message","role":"assistant","content":[],"model":"claude-3-5-sonnet","role":"assistant"}}\n\n'
            yield 'event: content_block_start\ndata: {"type":"content_block_start","index":0,"content_block":{"type":"text","text":""}}\n\n'
            
            # 2. Iterate OpenAI chunks and translate them into Anthropic frames on the fly
            async for chunk in response:
                choices = chunk.choices
                if choices and len(choices) > 0:
                    delta = choices[0].delta
                    text_content = getattr(delta, "content", "") or ""
                    if text_content:
                        # Escape newlines safely for JSON payloads
                        safe_text = json.dumps(text_content)
                        yield f'event: content_block_delta\ndata: {{"type":"content_block_delta","index":0,"delta":{{"type":"text_delta","text":{safe_text}}}}}\n\n'
            
            # 3. Clean closure frames
            yield 'event: content_block_stop\ndata: {"type":"content_block_stop","index":0}\n\n'
            yield 'event: message_stop\ndata: {"type":"message_stop"}\n\n'

        return StreamingResponse(make_anthropic_stream(), media_type="text/event-stream")
    
    # Non-streaming fallback converter
    content_text = response.choices[0].message.content
    anthropic_json = {
        "id": "msg_mock",
        "type": "message",
        "role": "assistant",
        "model": "claude-3-5-sonnet",
        "content": [{"type": "text", "text": content_text}],
        "stop_reason": "end_turn"
    }
    return anthropic_json

# Add root route to eliminate 404 HEAD warnings from the CLI initialization check
@app.head("/")
@app.get("/")
async def root_check():
    return {"status": "ok"}

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=4000)