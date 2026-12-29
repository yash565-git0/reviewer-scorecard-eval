"""Minimal Sarvam AI chat completion smoke test."""

import os

from dotenv import load_dotenv
from sarvamai import SarvamAI

load_dotenv()

client = SarvamAI(api_subscription_key=os.environ["SARVAM_API_KEY"])

response = client.chat.completions_v2(
    model="glm5.3",
    messages=[{"role": "user", "content": "Say hello in one short sentence."}],
    reasoning_effort="low",
    max_tokens=1024,
)

print(response.choices[0].message.content)
