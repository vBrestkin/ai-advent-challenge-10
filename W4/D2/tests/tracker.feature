Feature: Tool backed by an HTTP API
  Scenario Outline: The MCP subprocess reads the tracker and surfaces failures
    Given a tracker reachable through a mock HTTP API
    When the agent requests order <order>
    Then the MCP result contains <expected>

    Examples:
      | order | expected        |
      | A-104 | 2390            |
      | Z-000 | HTTP 404        |
      | T-408 | timeout         |
      | X-503 | HTTP 503        |
      | X-502 | connection      |
