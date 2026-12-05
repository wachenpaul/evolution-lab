"""Tool-using chat loop, adapted from upstream DGM llm_withtools.py for native OpenAI tool calls."""
import json

import openai

from llm import create_client
from tools import load_all_tools


def process_tool_call(tools_dict, tool_name, arguments):
    try:
        if tool_name not in tools_dict:
            return f'Error: unknown tool {tool_name!r}. Available: {", ".join(sorted(tools_dict))}'
        tool_input = json.loads(arguments or '{}')
        if not isinstance(tool_input, dict):
            return 'Error: tool arguments must be a JSON object'
        return str(tools_dict[tool_name]['function'](**tool_input))
    except Exception as error:
        return f'Error: {error}'


def tool_spec(info):
    return {'type': 'function', 'function': {'name': info['name'], 'description': info.get('description', ''),
                                             'parameters': info.get('input_schema') or {'type': 'object'}}}


def chat_with_agent(msg, msg_history=None, logging=print):
    """Run the agent until it answers without a tool call or the kernel ends the session."""
    client, model = create_client()
    tools = load_all_tools(logging=logging)
    tools_dict = {tool['info']['name']: tool for tool in tools}
    specs = [tool_spec(tool['info']) for tool in tools]
    messages = list(msg_history or []) + [{'role': 'user', 'content': msg}]
    logging(f'\n========== User Instruction ==========\n{msg}')
    while True:
        try:
            response = client.chat.completions.create(model=model, messages=messages, tools=specs)
        except openai.APIStatusError as error:
            logging(f'\n========== Session ended ==========\n{error}')
            break
        message = response.choices[0].message
        messages.append(message.model_dump(exclude_none=True))
        logging(f'\n========== Agent Response ==========\n{message.content or ""}')
        if not message.tool_calls:
            break
        for call in message.tool_calls:
            result = process_tool_call(tools_dict, call.function.name, call.function.arguments)
            logging(f'Tool Used: {call.function.name}\nTool Input: {call.function.arguments}\nTool Result: {result}')
            messages.append({'role': 'tool', 'tool_call_id': call.id, 'content': result})
    return messages
