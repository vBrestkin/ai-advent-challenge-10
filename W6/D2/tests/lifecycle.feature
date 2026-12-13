Feature: Show the lifecycle of local streaming generation
  Scenario: The first fragment appears while the generation is still active
    Given a controllable local Ollama server
    When I submit the first question
    Then it shows loading and a partial answer before the last fragment

  Scenario: A second question receives a busy response immediately
    Given a controllable local Ollama server
    When I submit the first question
    Then a concurrent question is rejected while the first continues

  Scenario: Closing the client stops an in-flight response
    Given a controllable local Ollama server
    When I submit the first question
    Then stopping the assistant closes the connection and frees the generation slot
