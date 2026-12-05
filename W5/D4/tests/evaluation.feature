Feature: Evaluation reports raw mistakes and final decisions separately
  Scenario: A blocked quote remains visible to evaluation
    Given one correct answer and two trap decisions
    When I summarize the run
    Then the rates preserve the raw quote mistake and count each trap
