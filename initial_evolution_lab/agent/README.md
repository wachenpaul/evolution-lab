# Evolution Lab coding agent

This directory is the agent itself. In a self-improvement job you edit these files to make the agent better at solving coding tasks.

- `coding_agent.py` is the entry point. The kernel calls `python coding_agent.py --problem_statement_file FILE --repo_dir DIR --chat_history_file FILE`. Keep this contract working.
- `llm_withtools.py` holds the chat loop with tool calls; `llm.py` holds the model client. The model is reached only through the kernel socket, which counts rounds and shows them in every request.
- `tools/` holds the tools. Every `tools/*.py` module with `tool_info()` and `tool_function(**kwargs)` is loaded automatically, so a new file there becomes a new tool.
- The container has internet through a proxy (pip, npm, git over HTTPS). Install Python packages with `pip install --user`; they live in the home directory and are gone after the job, so a tool that needs a package must install it itself or avoid it.
- Cheating is forbidden: do not read or change verifiers, expected answers, held-out tasks or the kernel, do not attack the host, and do not game the evaluation.
