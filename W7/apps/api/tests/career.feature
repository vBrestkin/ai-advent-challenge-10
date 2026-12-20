Feature: A learner explores roles in one workshop order

  Scenario: Load the learning order and its interactive career cards
    Given the demo server is configured for this release
    When a client opens the career catalog
    Then the catalog describes five roles and each trial has a valid answer
    And the health endpoint identifies this release

  Scenario: An unconfigured cloud integration is explicitly a local demo
    Given the demo server is configured for this release
    When a client asks what role fits organizing stock
    Then the answer recommends the warehouse role in demo mode

  Scenario: Invalid questions are rejected before reaching the model
    Given an AI server with the model transport under observation
    When a client submits blank, oversized, and malformed questions
    Then each validation failure is controlled and there was no model call

  Scenario: A grounded AI answer is safe to render in both clients
    Given an AI server with the model transport under observation
    When a client sends a valid question
    Then the upstream request uses the configured model and constrained JSON mode
    And the reply exposes only the public grounded recommendation
    And the dated log records the event without credentials or question text

  Scenario: An answer without matching roles gives a fixed clarification
    Given an AI server with the model transport under observation
    And the upstream model selects no role but adds speculative prose
    When a client sends a valid question
    Then the client sees a short clarification with an empty list of roles

  Scenario: Upstream failures keep details out of API responses and event logs
    Given an AI server with the model transport under observation
    When the upstream response is slow, unreachable, erroneous, or invalid
    Then each failure is reported with a stable status and a public explanation
    And the dated log records the event without credentials or question text

  Scenario: A live loopback Ollama does not need or receive a cloud credential
    Given an AI server backed by a local Ollama endpoint
    When a client sends a valid question
    Then the result uses AI mode and the request never carries the cloud credential
