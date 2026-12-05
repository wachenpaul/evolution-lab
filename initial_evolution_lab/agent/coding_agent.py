"""Coding agent, adapted from upstream DGM coding_agent.py for Evolution Lab.

Entry contract used by the kernel (keep it working when you change this agent):
    python coding_agent.py --problem_statement_file FILE --repo_dir DIR --chat_history_file FILE
"""
import argparse

from llm_withtools import chat_with_agent


class AgenticSystem:
    def __init__(self, problem_statement, repo_dir, chat_history_file):
        self.problem_statement = problem_statement
        self.repo_dir = repo_dir
        self.chat_history_file = chat_history_file
        open(chat_history_file, 'w').close()

    def log(self, message):
        with open(self.chat_history_file, 'a') as history:
            history.write(f'{message}\n')

    def forward(self):
        instruction = f"""I have uploaded a code repository in the directory {self.repo_dir}. Help solve the following problem.

<problem_description>
{self.problem_statement}
</problem_description>

Your task is to make changes to the files in the {self.repo_dir} directory to address the <problem_description>. You can run commands and Python scripts with the bash tool to test your changes."""
        chat_with_agent(instruction, logging=self.log)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--problem_statement_file', required=True)
    parser.add_argument('--repo_dir', required=True)
    parser.add_argument('--chat_history_file', required=True)
    args = parser.parse_args()
    with open(args.problem_statement_file) as problem:
        AgenticSystem(problem.read(), args.repo_dir, args.chat_history_file).forward()


if __name__ == '__main__':
    main()
