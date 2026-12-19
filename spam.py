"""Look for explicit scam requests in an unsolicited opening message."""
import re
import unicodedata


PROTECTIVE_LANGUAGE = re.compile(
    r"\b(?:never|do not|don['’]?t|should not|shouldn['’]?t)\b.{0,65}"
    r"\b(?:send|share|provide|forward|pay|transfer|deposit|enter|give)\b")
DISCUSSION = re.compile(r"\b(?:scam alert|scam warning|someone asked (?:me|us) to|got (?:this|a) message asking)\b")
CREDENTIAL_REQUEST = re.compile(
    r"\b(?:send|share|provide|forward|give|reply with)\s+"
    r"(?:(?:me|us)\s+)?(?:your\s+)?"
    r"(?:(?:telegram\s+)?(?:login|verification|one[- ]time|2fa)\s+code"
    r"|(?:wallet\s+)?(?:seed phrase|recovery phrase|private key))\b")
FEE_REQUEST = re.compile(
    r"\b(?:pay|send|transfer|deposit)\b.{0,45}\b"
    r"(?:upfront fee|advance fee|registration fee|activation fee|processing fee|refundable deposit)\b")
OFFER = re.compile(r"\b(?:work from home|job offer|job application|remote job|paid tasks|claim your prize|claim your winnings|you (?:have )?won)\b")
CRYPTO = re.compile(r"\b(?:crypto(?:currency)?|bitcoin|btc|usdt|ethereum)\b")
GUARANTEE = re.compile(r"\b(?:guaranteed\s+(?:(?:daily|weekly|monthly)\s+)?(?:profits?|returns?)|double your money)\b")
FUND_REQUEST = re.compile(r"\b(?:send|transfer|deposit|invest)\b.{0,30}(?:\$\s*\d|\b(?:\d+\s+)?(?:btc|usdt|bitcoin|crypto)\b)")


def looks_like_spam(text):
    text = ' '.join(unicodedata.normalize('NFKC', text or '').casefold().split())
    if PROTECTIVE_LANGUAGE.search(text) or DISCUSSION.search(text):
        return False
    return bool(CREDENTIAL_REQUEST.search(text) or
                (OFFER.search(text) and FEE_REQUEST.search(text)) or
                (CRYPTO.search(text) and GUARANTEE.search(text) and FUND_REQUEST.search(text)))
