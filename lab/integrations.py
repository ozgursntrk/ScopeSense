"""External services are opt-in and require user-provided secrets."""

import os
from xml.sax.saxutils import escape

import requests


def azure(audio=None, text=""):
    if os.getenv("ENABLE_AZURE") != "1":
        raise ValueError("Azure Speech is disabled.")
    region = os.environ["AZURE_SPEECH_REGION"]
    headers = {"Ocp-Apim-Subscription-Key": os.environ["AZURE_SPEECH_KEY"]}
    if audio:
        url = f"https://{region}.stt.speech.microsoft.com/speech/recognition/conversation/cognitiveservices/v1?language=en-US"
        headers["Content-Type"] = "audio/wav; codecs=audio/pcm; samplerate=16000"
        payload = audio
    else:
        url = f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1"
        headers.update(
            {
                "Content-Type": "application/ssml+xml",
                "X-Microsoft-OutputFormat": "audio-24khz-48kbitrate-mono-mp3",
                "User-Agent": "ScopeSense",
            }
        )
        payload = (
            "<speak version='1.0' xml:lang='en-US'><voice name='en-US-JennyNeural'>"
            + escape(text[:1200])
            + "</voice></speak>"
        ).encode()
    response = requests.post(url, data=payload, headers=headers, timeout=30)
    response.raise_for_status()
    return response.json().get("DisplayText", "") if audio else response.content


def telegram(summary):
    if os.getenv("ENABLE_TELEGRAM") != "1":
        raise ValueError("Telegram is disabled.")
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": summary[:4000]},
        timeout=15,
    ).raise_for_status()
