Feature: Exploring and saving a workshop trial with a career assistant

  Scenario: The model finds professions before opening a real trial
    Given a career assistant with an observed model transport
    When the model requests a search and then the trial it found
    Then both confirmed tool results reach the model with matching call IDs
    And the reply includes the real role and a curated source
    And the learner sees a plain text introduction without a solved trial in the source

  Scenario: An unclear question is followed by a grounded answer
    Given a career assistant with an observed model transport
    When a vague question is followed by an interest and a related follow-up
    Then the first reply asks for clarification and the follow-up can open the earlier trial

  Scenario: A tool failure cannot be reported as success
    Given a career assistant with an observed model transport
    When the model asks to open a role it did not retrieve
    Then the model receives a structured tool error and the client sees a truthful status

  Scenario: A proposed save needs explicit confirmation from its own session
    Given a career assistant with an observed model transport
    When the model proposes saving a found trial
    Then the plan is empty and another session cannot confirm the proposal
    And confirming twice saves exactly one trial across application restarts

  Scenario: A proposed status update can be cancelled
    Given a career assistant with an observed model transport
    When a saved trial is followed by a proposal to mark it done
    Then cancelling twice keeps the original trial status

  Scenario: An expired proposal cannot be confirmed
    Given a career assistant with an observed model transport
    When a save proposal passes its confirmation deadline
    Then confirmation is rejected and the plan remains empty
