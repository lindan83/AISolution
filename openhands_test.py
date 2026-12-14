import os

from openhands.sdk import Agent, Conversation, Tool
from openhands.tools.file_editor import FileEditorTool
from openhands.tools.task_tracker import TaskTrackerTool
from openhands.tools.terminal import TerminalTool
from openhands_utils import build_openhands_llm


def main() -> None:
    llm = build_openhands_llm()

    agent = Agent(
        llm=llm,
        tools=[
            Tool(name=TerminalTool.name),
            Tool(name=FileEditorTool.name),
            Tool(name=TaskTrackerTool.name),
        ],
    )

    conversation = Conversation(agent=agent, workspace=os.getcwd())

    conversation.send_message(
        message="Write 3 facts about the current project into FACTS.txt."
    )
    conversation.run()
    print("All done!")


if __name__ == "__main__":
    main()
