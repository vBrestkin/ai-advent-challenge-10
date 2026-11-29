Feature: Scheduled model tasks use persistent MCP data
  Scenario: Three automatic collections feed the scheduled summary
    Given a clean schedule database
    When the scheduler runs in the background
    Then the summary sees all three distinct collection records
