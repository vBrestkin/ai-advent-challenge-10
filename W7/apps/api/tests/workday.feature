Feature: Explore an ordinary workday through one profession

  Scenario Outline: A learner opens an ordinary workday
    Given the workday model is available
    When the learner opens the workday for "<profession>"
    Then they see three ordered periods generated for "<name>" without tool calls
    And the provided context for "<profession>" represents an ordinary day

    Examples:
      | profession  | name               |
      | quality     | Контролёр качества |
      | cnc         | Оператор ЧПУ       |
      | welder      | Сварщик            |
      | warehouse   | Кладовщик          |
      | accounting  | Бухгалтер          |

  Scenario: A follow-up uses the conversation without giving instructions from its history
    Given the workday model is available
    When the learner asks a follow-up with earlier turns in the selected workday
    Then the model receives the recent turns as data and answers for the same role
    And personal question texts are absent from operational logs

  Scenario: Choosing another profession starts a new workday
    Given the workday model is available
    When the learner opens a different profession in the same session
    Then the new workday only contains the new profession context

  Scenario: Missing provider configuration leaves a factual guide for every profession
    Given the workday model is disconnected
    When the learner opens each profession
    Then each has a local three-period guide with no model requests

  Scenario: Model timeout leaves a workday guide in the active session
    Given the workday model keeps timing out
    When the learner opens the workday for "quality"
    Then they receive an informative three-period guide after one retry

  Scenario: Invalid model output leaves a factual guide
    Given the workday model returns an incomplete timeline
    When the learner opens the workday for "quality"
    Then the response falls back to a complete local timeline

  Scenario: Invalid inputs are rejected before using the model
    Given the workday model is available
    When the learner submits malformed workday requests
    Then every malformed request is rejected before contacting the model

  Scenario: Model usage shares the existing assistant session limit
    Given the workday model is available with a one-request session quota
    When a learner uses the workday and then the assistant in the same session
    Then the assistant reports the existing limit and only one model request is made
