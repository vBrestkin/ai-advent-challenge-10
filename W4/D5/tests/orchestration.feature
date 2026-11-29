Feature: Several MCP servers operate independently
  Scenario: Colliding names resolve across three connections
    Given the orchestration demo with three MCP servers
    When the model completes a cross-server workflow
    Then the calls are ordered and all sessions close

  Scenario: Start with one unavailable server
    Given the orchestration demo with three MCP servers
    When the tracker cannot start
    Then the remaining servers work and the missing amount is explicit
