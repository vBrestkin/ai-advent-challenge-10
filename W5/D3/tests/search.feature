Feature: Search ranking variants
  Scenario: An exact error code rescues dense retrieval
    Given similar passages with confusable error codes
    When vector and hybrid search are run at the same output depth
    Then exact evidence displaces the semantic decoy

  Scenario: The similarity filter can abstain
    Given similar passages with confusable error codes
    When a high similarity threshold is applied
    Then irrelevant candidates are removed from the returned context

  Scenario: Query rewriting keeps version and function identifiers
    Given an LLM that accidentally omits the technical identifiers
    When a technical question is rewritten
    Then the returned query keeps the exact identifiers without answering the question

  Scenario: A query rewrite is shared across two indexes and a restart
    Given similar passages with confusable error codes
    And a control question and two indexes
    When the comparison runs twice with the same configuration
    Then only one paid rewrite is used and all variants appear in both indexes
