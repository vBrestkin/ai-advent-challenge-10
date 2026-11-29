Feature: Composition stops on missing or failed intermediate data
  Scenario Outline: The pipeline records the stop and avoids an invalid save
    Given a fresh pipeline directory
    When the agent runs the <mode> chain
    Then the completed steps are <count> and save status is <saved>

    Examples:
      | mode  | count | saved |
      | ok    | 3     | yes   |
      | empty | 1     | no    |
      | error | 2     | no    |
      | skip  | 0     | no    |
      | wrong | 1     | no    |
