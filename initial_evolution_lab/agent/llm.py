"""Model client for the agent, adapted from upstream DGM llm.py.

The container has no route to the model server. The kernel serves an
OpenAI-compatible endpoint on a Unix socket and counts rounds there.
"""
import os

import httpx
import openai

SOCKET = os.environ.get('EVOLUTION_LAB_MODEL_SOCKET', '/run/evolution-lab/model.sock')
MODEL = 'qwen'


def create_client():
    client = openai.OpenAI(api_key='kernel-channel', base_url='http://kernel/v1', max_retries=2, timeout=None,
                           http_client=httpx.Client(transport=httpx.HTTPTransport(uds=SOCKET), timeout=None))
    return client, MODEL
