Feature: A grounded conversation keeps its task and sources on disk
  Scenario: An elliptical question finds the same subject after restarting
    Given an existing conversation about a vault with a task limit
    When a colleague reopens it and asks an elliptical question
    Then the standalone query gets a source and keeps the goal and limit

  Scenario: A model outage leaves the transcript intact
    Given an existing conversation about a vault with a task limit
    When the model fails while interpreting the next question
    Then the last committed history remains intact

  Scenario: A rewrite must not add another question
    Given an existing conversation about a vault with a task limit
    When the model adds a second question to the rewritten query
    Then the original wording is used for retrieval
