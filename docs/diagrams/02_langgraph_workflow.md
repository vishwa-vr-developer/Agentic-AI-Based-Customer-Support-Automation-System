# Diagram B – LangGraph Multi-Agent Workflow

Implemented in Phase 4; the `customer` node and database tools were added in Phase 6. Routing rules and state: [LANGGRAPH_ARCHITECTURE.md](../LANGGRAPH_ARCHITECTURE.md).

Dotted lines are conditional edges. Only the specialists the Supervisor plans are executed.

```mermaid
flowchart TD
    S(["START"]) --> C["query_classification"]
    C --> SA["sentiment_analysis"]
    SA --> SUP{"supervisor"}
    SUP -.-> CU["customer"]
    CU --> SUP
    SUP -.-> O["order"]
    SUP -.-> P["payment"]
    SUP -.-> R["refund"]
    SUP -.-> K["knowledge_base"]
    O --> SUP
    P --> SUP
    R --> SUP
    K --> SUP
    SUP -.-> E["human_escalation"]
    SUP -.-> RG["response_generation"]
    E -.->|"approval required"| H["human_review (interrupt)"]
    E -.->|"no approval needed"| RG
    H --> RG
    RG --> END(["END"])
```
