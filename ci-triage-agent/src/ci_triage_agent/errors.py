"""Exceptions raised by the integration layer.

Tools raise instead of returning "Error: ..." strings. In a fixed workflow an
error string would flow into the next LLM node as if it were real data and end
up in the RCA email.
"""


class ToolError(RuntimeError):
    """An external integration (Jenkins, GitHub, SMTP) failed."""


class JenkinsError(ToolError):
    pass


class GitHubError(ToolError):
    pass


class EmailError(ToolError):
    pass
