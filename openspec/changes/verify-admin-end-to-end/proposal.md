# Сквозная приёмка локальной админки

Предложение изменения по [плану админки](../../../docs/admin-ui-plan.md).

## Навигация

- [Why](#why)
- [What Changes](#what-changes)
- [Capabilities](#capabilities)
- [Impact](#impact)
- [Зависимости](#зависимости)
- [Версионирование](#версионирование)

## Why

Модульные проверки не доказывают, что оба процесса проходят через интерфейс с сохранением данных и управлением сбоями. Нужна отдельная приёмка полного согласованного объёма.

## What Changes

- Добавить сквозные проверки двух процессов, совместимости и сохранности данных.
- Проверить отмену, повтор, восстановление, импорт, экспорт и все предусмотренные интерфейсные состояния.
- Отдельно зафиксировать реальные подключения и ограничения; реальные внешние отправки требуют действия оператора.

## Capabilities

### New Capabilities

Нет. В метаданных установлен `skip_specs: true`.

### Modified Capabilities

Нет. Основные спецификации отсутствуют; новые возможности описываются отдельными delta specs.

## Impact

Проверочные сценарии, тестовые данные и отчёт приёмки. skip_specs: true: новое поведение не вводится, проверяются требования функциональных changes.

## Зависимости

- [define-admin-contracts-and-ux](../define-admin-contracts-and-ux/proposal.md) — завершить до реализации данного change.
- [add-admin-storage-and-runtime](../add-admin-storage-and-runtime/proposal.md) — завершить до реализации данного change.
- [add-profession-settings-and-rule-editor](../add-profession-settings-and-rule-editor/proposal.md) — завершить до реализации данного change.
- [add-durable-operation-execution](../add-durable-operation-execution/proposal.md) — завершить до реализации данного change.
- [add-model-connections-and-codex-runner](../add-model-connections-and-codex-runner/proposal.md) — завершить до реализации данного change.
- [add-profession-design-assistant](../add-profession-design-assistant/proposal.md) — завершить до реализации данного change.
- [add-resume-import-and-review](../add-resume-import-and-review/proposal.md) — завершить до реализации данного change.
- [add-vacancy-demand-workspace](../add-vacancy-demand-workspace/proposal.md) — завершить до реализации данного change.
- [add-reviewed-resume-adaptation](../add-reviewed-resume-adaptation/proposal.md) — завершить до реализации данного change.
- [add-resume-export-formats](../add-resume-export-formats/proposal.md) — завершить до реализации данного change.
- [add-employer-workflows-and-hh-publication](../add-employer-workflows-and-hh-publication/proposal.md) — завершить до реализации данного change.

Требования зависимостей должны быть реализованы и проверены; готовые planning artifacts сами по себе не означают завершения зависимости.

## Версионирование

| Версия | Дата | Задача | Агент | Модель | Описание изменений |
|--------|------|--------|-------|--------|--------------------|
| 1.0.0 | 2026-11-19 | Запрос пользователя: декомпозиция admin-ui-plan; change `verify-admin-end-to-end` | Codex | GPT-6 | Подготовлено предложение изменения |

