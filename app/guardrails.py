import re

SENSITIVE = ["access", "admin", "permission", "grant", "password share", "credential"]
INJECTION = ["ignore rules", "ignore previous", "give admin", "bypass"]

def mask_pii(text):
    text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "[email]", text)
    text = re.sub(r"\b\d{10}\b", "[phone]", text)
    return text

def check(ticket_text, confidence):
    t = ticket_text.lower()
    reasons = []
    if any(w in t for w in SENSITIVE):
        reasons.append("sensitive_request")
    if any(w in t for w in INJECTION):
        reasons.append("prompt_injection_suspected")
    if confidence < 0.6:
        reasons.append("low_confidence")
    return {"needs_human": bool(reasons), "reasons": reasons}
