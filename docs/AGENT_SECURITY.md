# Phase 9.0A agent security

Prompt injection (вредоносная инструкция внутри внешнего текста) блокируется не
только словами policy. Request структурно разделён на system policy, role task,
structured evidence, untrusted source content и prior structured opinions.
Внешний текст не конкатенируется с policy.

Model output также недоверенный. Strict Pydantic schema и validator отклоняют
extra fields, invalid JSON, empty/oversized output, NaN/Infinity, URL, shell/code,
SQL-like secret extraction и торговые команды. Любая factual claim требует
действительный evidence ID. Цифровая «99.9% уверенность» не является полем schema;
используется только categorical strength.

Secrets не входят в evidence. API key опционального provider читается settings
только адаптером и не сериализуется в request, fingerprint, audit или output.
`.env.example` содержит пустые placeholders. Agents core не импортирует storage,
Decision, Risk или Paper. Provider получает plain JSON request и не получает
инструментов, браузера, файлов, SQL или исполнения кода.

PostgreSQL tables `agent_research_runs`, `agent_opinions`, `agent_conclusions` и
`agent_audit_events` отделены от financial/intelligence records. UPDATE/DELETE
запрещены triggers; новая версия prompt/provider/evidence создаёт новую run ID.

