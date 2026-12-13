Feature: Compare local models under controlled conditions

  Scenario: Only one setting changes per variant
    Given the baseline configuration
    When the experiment variants are generated
    Then each variant isolates its named factor

  Scenario: Measure the first visible output
    Given an Ollama stream with thinking followed by visible text
    When the response is measured
    Then the time starts at request dispatch and ends on the first visible fragment
    And the generation rate is calculated from Ollama counters

  Scenario: Keep unrelated model processes out of RAM measurements
    Given process rows for two separate Ollama servers
    When the benchmark server tree is sampled
    Then only RAM from that server and its descendants is counted

  Scenario: Select a real supporting chunk for each question
    Given an index with neighboring chunks containing similar facts
    When the control question receives its supporting chunk
    Then the chosen chunk contains the recorded evidence sentence

  Scenario: Check an inflected or punctuated answer
    Given a control question with explicitly allowed answer forms
    When the model answers using a numeric ordinal
    Then the answer still receives credit
