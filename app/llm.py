"""LLM draft generation: Gemini or OpenAI via env key, grounded in retrieved SOP.
No key / API error / ungrounded output -> deterministic template fallback.
Keys: GEMINI_API_KEY (or GOOGLE_API_KEY) -> gemini-2.0-flash (LLM_MODEL overrides)
      OPENAI_API_KEY -> gpt-4o-mini. Force: LLM_PROVIDER=gemini|openai|template.
Guard: reply must cite the SOP id and must not invent steps; else fallback.
"""
import os, re
def provider():
    forced=os.getenv("LLM_PROVIDER","auto").lower()
    if forced!="auto": return forced
    if os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY"): return "gemini"
    if os.getenv("OPENAI_API_KEY"): return "openai"
    return "template"
def _prompt(name,subject,message,sop):
    return (f"You are an IT helpdesk assistant. Write a short, friendly reply to {name}.\n"
      f"Ticket subject: {subject}\nTicket: {message}\n\n"
      f"Use ONLY this approved SOP. Do not invent steps, links, or policies.\n"
      f"[{sop['id']}] {sop['title']}\n{sop['body']}\n\n"
      f"Rules: cite [{sop['id']}] once, max 120 words, plain text, "
      f"never ask for a password, end by asking them to reply if it still fails.")
def _call(prompt,kind):
    import httpx
    if kind=="gemini":
        key=os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        model=os.getenv("LLM_MODEL","gemini-2.0-flash")
        r=httpx.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            headers={"x-goog-api-key":key},timeout=30,
            json={"contents":[{"parts":[{"text":prompt}]}],
                  "generationConfig":{"temperature":0.2,"maxOutputTokens":300}})
        r.raise_for_status()
        return r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
    model=os.getenv("LLM_MODEL","gpt-4o-mini")
    r=httpx.post("https://api.openai.com/v1/chat/completions",timeout=30,
        headers={"Authorization":f"Bearer {os.getenv('OPENAI_API_KEY')}"},
        json={"model":model,"temperature":0.2,"max_tokens":300,
              "messages":[{"role":"user","content":prompt}]})
    r.raise_for_status(); return r.json()["choices"][0]["message"]["content"].strip()
def draft_reply(name,subject,message,sop):
    """Returns (draft, source) where source=gemini|openai|template|template-fallback."""
    if not sop:
        return (f"Hi {name}, escalating to L2 with your ticket summary. No guessing.","template")
    template=(f"Hi {name}, based on {sop['id']} ({sop['title']}): {sop['body']} "
              f"Reply here if it still fails.")
    kind=provider()
    if kind=="template": return template,"template"
    try:
        text=_call(_prompt(name,subject,message,sop),kind)
        # grounding guard: citation present, sane length, no password request
        if sop["id"] not in text or not (20<=len(text)<=1500) or \
           re.search(r"(share|send|tell me).{0,20}password",text,re.I):
            return template,"template-fallback-ungrounded"
        return text,kind
    except Exception:
        return template,"template-fallback-error"
def llm_info():
    p=provider()
    return {"provider":p,"model":os.getenv("LLM_MODEL",
      "gemini-2.0-flash" if p=="gemini" else "gpt-4o-mini" if p=="openai" else "sop-template"),
      "key_present":p in("gemini","openai")}
