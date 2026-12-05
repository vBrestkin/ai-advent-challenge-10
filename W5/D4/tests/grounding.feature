Feature: Answers are grounded in literal source excerpts
  Scenario: A valid answer includes verifiable citations
    Given relevant indexed records
    When the model returns an extractive answer with a correct citation
    Then the assistant publishes the answer and exact source metadata

  Scenario: Weak context stops before the model call
    Given weak indexed records
    When the assistant searches for an answer
    Then it asks for clarification without calling the model

  Scenario Outline: Invalid model evidence is recorded and refused
    Given relevant indexed records
    When the model returns <defect>
    Then the assistant refuses and records <mismatches> unverified quotes

    Examples:
      | defect               | mismatches |
      | a changed quote      | 1          |
      | a quote with bad ID  | 1          |
      | bad source metadata  | 1          |
      | a different answer   | 0          |
      | no citations         | 0          |
      | malformed JSON       | 0          |
      | an abstention        | 0          |

  Scenario: A literal citation with a similar code cannot answer the asked code
    Given relevant indexed records
    When the model cites BS-417 in reply to a question about BS-999
    Then the assistant refuses even though the quote is literal
