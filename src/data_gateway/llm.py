"""Small compatible tool-calling model adapter; credentials remain in the process environment."""
import os
import httpx


class ToolCallingModel:
    kind = 'real_model'

    def __init__(self, model=None):
        self.provider = os.getenv('GRID_AGENT_LLM_PROVIDER', 'deepseek')
        self.model = model or os.getenv('GRID_AGENT_LLM_MODEL', 'deepseek-flash')
        default_url = 'https://api.deepseek.com' if self.provider == 'deepseek' else None
        self.base_url = os.getenv('GRID_AGENT_LLM_BASE_URL', default_url)
        key_env = os.getenv('GRID_AGENT_LLM_KEY_ENV', 'DEEPSEEK_API_KEY' if self.provider == 'deepseek' else 'GRID_AGENT_LLM_API_KEY')
        self.key = os.getenv(key_env)
        if not self.base_url or not self.key:
            raise ValueError(f'Model configuration is incomplete: provider/base URL and {key_env} are required')

    async def complete(self, messages, tools):
        payload = {'model': self.model, 'messages': messages, 'tools': tools,
                   'tool_choice': 'auto', 'max_tokens': 8192, 'temperature': .2}
        if self.provider == 'deepseek':
            payload['thinking'] = {'type': 'disabled'}
        async with httpx.AsyncClient(timeout=180, trust_env=False) as client:
            response = await client.post(self.base_url.rstrip('/')+'/chat/completions', json=payload,
                                         headers={'Authorization': 'Bearer '+self.key})
        if response.status_code != 200:
            message = f'Model API returned HTTP {response.status_code}'
            try:
                detail = response.json().get('error', {}).get('message', '')
                message += ': '+str(detail).replace(self.key, '[redacted]')[:600]
            except (ValueError, AttributeError):
                pass
            raise RuntimeError(message)
        body = response.json()
        message = body['choices'][0]['message']
        # Keep provider-required reasoning context in memory for protocol round-trip,
        # but the runner never persists hidden reasoning_content to its audit logs.
        return message, body.get('usage', {})
