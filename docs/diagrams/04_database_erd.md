# Diagram D – Database Entity Relationship Diagram

Implemented in Phase 2, extended in Phase 6 (SQLAlchemy models in `backend/app/models/`, migration in
`backend/alembic/versions/`). See [DATABASE_ARCHITECTURE.md](../DATABASE_ARCHITECTURE.md)
for table descriptions, constraints and delete behaviour.

Column `metadata` is exposed as the Python attribute `meta` (SQLAlchemy reserves `metadata`).
`document_chunks.embedding` is `vector(768)` by default (configurable, see the architecture document).

```mermaid
erDiagram
    users ||--o| customers : "has profile"
    users ||--o{ knowledge_documents : "uploads"
    users ||--o{ support_tickets : "assigned to"
    users ||--o{ escalation_requests : "reviews"
    customers ||--o{ orders : "places"
    customers ||--o{ support_tickets : "opens"
    customers ||--o{ conversations : "starts"
    customers ||--o{ escalation_requests : "subject of"
    orders ||--o{ payments : "paid by"
    orders ||--o{ order_items : "contains"
    products ||--o{ order_items : "ordered as"
    orders ||--o{ refunds : "refund requested"
    payments ||--o{ refunds : "refunds against"
    customers ||--o{ refunds : "requests"
    escalation_requests ||--o{ refunds : "decides"
    conversations ||--o{ escalation_requests : "paused for"
    support_tickets ||--o{ ticket_events : "history"
    conversations ||--o{ messages : "contains"
    conversations ||--o{ agent_execution_logs : "traced by"
    support_tickets ||--o{ escalation_requests : "escalated as"
    knowledge_documents ||--o{ document_chunks : "split into"

    users {
        uuid id PK
        string email UK
        string hashed_password
        string full_name
        string role
        boolean is_active
        boolean is_verified
        timestamptz created_at
        timestamptz updated_at
    }
    customers {
        uuid id PK
        uuid user_id FK
        string phone
        text address
        string city
        string state
        string postal_code
        string country
        timestamptz created_at
        timestamptz updated_at
    }
    products {
        uuid id PK
        string product_name
        text description
        string category
        numeric price
        int stock_quantity
        boolean is_active
        timestamptz created_at
        timestamptz updated_at
    }
    orders {
        uuid id PK
        uuid customer_id FK
        string order_number UK
        string order_status
        numeric total_amount
        text shipping_address
        string tracking_number
        date estimated_delivery
        timestamptz delivered_at
        timestamptz cancelled_at
        timestamptz ordered_at
        timestamptz updated_at
    }
    payments {
        uuid id PK
        uuid order_id FK
        string payment_reference UK
        string payment_method
        string payment_status
        numeric amount
        string currency
        timestamptz transaction_date
        timestamptz created_at
        timestamptz updated_at
    }
    support_tickets {
        uuid id PK
        uuid customer_id FK
        string ticket_number UK
        string subject
        text description
        string category
        string priority
        string status
        uuid assigned_agent_id FK
        text resolution_notes
        timestamptz created_at
        timestamptz updated_at
        timestamptz resolved_at
    }
    conversations {
        uuid id PK
        uuid customer_id FK
        string conversation_title
        string conversation_status
        timestamptz archived_at
        timestamptz created_at
        timestamptz updated_at
    }
    messages {
        uuid id PK
        uuid conversation_id FK
        string sender_type
        text message_content
        string agent_name
        jsonb metadata
        timestamptz created_at
    }
    knowledge_documents {
        uuid id PK
        string document_name
        string original_filename
        string file_type
        string file_hash UK
        string storage_path
        string ingestion_status
        uuid uploaded_by FK
        string source
        string category
        string visibility
        int document_version
        boolean is_current
        uuid replaces_document_id FK
        string ingestion_error
        timestamptz created_at
        timestamptz updated_at
    }
    document_chunks {
        uuid id PK
        uuid document_id FK
        int chunk_index
        text chunk_content
        vector embedding
        jsonb metadata
        timestamptz created_at
    }
    escalation_requests {
        uuid id PK
        uuid customer_id FK
        uuid ticket_id FK
        text reason
        string priority
        string escalation_status
        uuid assigned_support_agent_id FK
        text resolution_notes
        uuid conversation_id FK
        string idempotency_key UK
        boolean requires_approval
        jsonb context
        uuid decided_by_id FK
        timestamptz created_at
        timestamptz updated_at
        timestamptz resolved_at
    }
    order_items {
        uuid id PK
        uuid order_id FK
        uuid product_id FK
        string product_name
        int quantity
        numeric unit_price
        timestamptz created_at
        timestamptz updated_at
    }
    refunds {
        uuid id PK
        string refund_number UK
        uuid order_id FK
        uuid payment_id FK
        uuid customer_id FK
        numeric amount
        string currency
        string reason_code
        text reason_text
        string status
        string idempotency_key UK
        uuid conversation_id FK
        uuid escalation_id FK
        jsonb evaluation
        uuid decided_by_id FK
        text decision_notes
        timestamptz decided_at
        string provider_reference
        timestamptz completed_at
        timestamptz created_at
        timestamptz updated_at
    }
    ticket_events {
        uuid id PK
        bigint sequence
        uuid ticket_id FK
        string event_type
        string actor_type
        uuid actor_user_id FK
        boolean is_internal
        text body
        string old_value
        string new_value
        timestamptz created_at
    }
    audit_logs {
        uuid id PK
        string actor_type
        uuid actor_id
        string action
        string entity_type
        uuid entity_id
        string outcome
        jsonb details
        timestamptz created_at
    }
    agent_execution_logs {
        uuid id PK
        uuid conversation_id FK
        string agent_name
        text input_summary
        text output_summary
        string execution_status
        int execution_time_ms
        text error_message
        jsonb metadata
        timestamptz created_at
    }
```
