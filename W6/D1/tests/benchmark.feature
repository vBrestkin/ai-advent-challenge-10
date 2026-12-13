Feature: Measure local inference without mixing phases
  Scenario: Timing is decoded from the Ollama nanosecond counters
    Given a complete generation with raw Ollama metrics
    When the counters are converted to a benchmark row
    Then load, prompt evaluation and decoding are reported independently

  Scenario: Memory counts only the dedicated local Ollama process tree
    Given a process list for two independent Ollama instances
    When RSS is summed for the dedicated listener
    Then the other Ollama generation is excluded
