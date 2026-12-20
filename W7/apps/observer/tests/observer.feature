Feature: The service observer provides evidence and email notifications

  Scenario: The model reads only the requested monitoring scope
    Given a canary incident and a model that requests metrics
    When an operator asks about the canary incident
    Then the answer is based on the matching monitoring result

  Scenario: The model times out after the monitoring tool succeeds
    Given the model can call monitoring but fails while composing the answer
    When an operator asks about the canary incident
    Then the observer reports the interruption and shows the actual measurements

  Scenario: The daily digest and both alerts survive a restart without duplicates
    Given an error burst and a crossed budget at reporting time
    When the worker polls again after restart
    Then exactly one digest, one error alert and one budget alert were delivered

  Scenario: SMTP failure is retried on the next poll
    Given a report is due and email temporarily rejects delivery
    When the next poll succeeds
    Then the worker delivered each due notification exactly once

  Scenario: Recovery makes a later error burst a new incident
    Given an incident was reported and the error rate returned to normal
    When the error rate breaches the threshold again
    Then another error alert is sent for the new incident
