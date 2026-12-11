# Diagram C – RAG Pipeline

Implemented in Phase 5; see [RAG_IMPLEMENTATION.md](../RAG_IMPLEMENTATION.md).

```mermaid
flowchart LR
    subgraph ING["Ingestion pipeline - offline, admin triggered"]
        direction TB
        U1["1. Upload document - PDF, DOCX, TXT, MD, CSV"] --> U2["2. Extract text"]
        U2 --> U3["3. Clean and preprocess"]
        U3 --> U4["4. Split into chunks"]
        U4 --> U5["5. Generate embeddings - Gemini"]
        U5 --> U6[("6. Store in PostgreSQL pgvector: document_chunks")]
    end

    subgraph QRY["Query pipeline - online, per customer question"]
        direction TB
        Q1["7. Customer question"] --> Q2["Embed question - Gemini"]
        Q2 --> Q3["8. Vector similarity search"]
        Q3 --> Q4["9. Threshold, optional rerank"]
        Q4 -->|"nothing relevant"| Q8["Say it was not found - no model call"]
        Q4 --> Q5["10. Build grounded prompt"]
        Q5 --> Q6["11. Gemini generates grounded answer"]
        Q6 --> Q7["12. Answer with source references"]
    end

    U6 -.->|"vectors searched"| Q3
```
