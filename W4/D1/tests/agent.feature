# language: en
Feature: Day 6 agent with real MCP discovery
  Scenario: A model routes a time conversion and then a local calculation
    Given the public clock MCP and the Day 6 calculator
    When the agent runs a mixed request
    Then both schemas reach the model and both results reach the agent

  Scenario: A disconnected or unavailable route cannot be invented
    Given the public clock MCP and the Day 6 calculator
    When the agent asks for an unavailable tool
    Then the router returns an explicit error and the local tool still works
