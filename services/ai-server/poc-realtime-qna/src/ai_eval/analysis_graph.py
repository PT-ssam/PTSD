"""LangGraph Studio entry points (see poc-realtime-qna/langgraph.json and docs/langgraph/README.md).

Absolute imports on purpose: `langgraph dev` loads this file by path with the project root on sys.path.
The practice-round graphs (judge / report) are registered below. They are for viewing structure in Studio;
real runs happen inside the server (runtime objects are passed through config).
"""
from src.ai_eval.proposals import build_analysis_graph

from src.ai_eval.round_graphs import (judge_graph as round_judge, next_question_graph as round_next_question,  # noqa: E402
                                      report_graph as round_report)

proposal_analysis = build_analysis_graph()
