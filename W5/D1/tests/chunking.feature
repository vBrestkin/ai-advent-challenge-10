Feature: Reproducible local document indexes
  Scenario: Chunking respects Markdown units and reports damage
    Given a Markdown note with a sentence, function, table and list
    When both chunking strategies run with a small target
    Then the structural version keeps whole units and the fixed version reports breaks

  Scenario: The local index stores metadata and vectors
    Given a Markdown note with a sentence, function, table and list
    When the structural chunks are indexed with test embeddings
    Then opening the index restores the chunks with metadata and unit vectors

  Scenario: The embedding backend rejects malformed vectors
    Given a mock embedding endpoint that returns bad data
    When the caller asks for embeddings
    Then a descriptive error is returned
