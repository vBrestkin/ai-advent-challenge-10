Feature: Generate a contextual text response through the shared model client

  Scenario: The response uses the requested JSON mode and shared latency and cost tracking
    Given the model returns an ordinary JSON completion
    When a feature requests one structured answer
    Then the provider receives no tool definitions and the attempt is measured

  Scenario: An unexpected tool call does not run when a feature asks for text
    Given the model responds with an unexpected mutation tool call
    When the feature requests plain content
    Then the result is rejected without running an action
