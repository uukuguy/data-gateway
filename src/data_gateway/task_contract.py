"""Versioned task status shared by providers; completion is not data coverage."""
from typing import Literal

from pydantic import Field, model_validator
from .contracts import StrictModel


class TaskProgress(StrictModel):
    completed: int = Field(ge=0)
    total: int | None = Field(default=None, ge=0)
    unit: Literal['rows', 'tasks', 'pages', 'shards']

    @model_validator(mode='after')
    def check_total(self):
        if self.total is not None and self.completed > self.total:
            raise ValueError('Completed progress exceeds total')
        return self


class TaskStatus(StrictModel):
    contract_version: Literal[1] = 1
    task_ref: str = Field(min_length=1)
    kind: Literal['export', 'delivery', 'measurement_query', 'record_query']
    state: Literal['queued', 'running', 'interrupted', 'cancelled', 'failed', 'succeeded', 'unavailable', 'paused', 'budget_exhausted']
    progress: TaskProgress
    execution_complete: bool
    terminal: bool
    recovery: Literal['advance', 'explicit_retry', 'new_task', 'none']
    delivery_availability: Literal['pending', 'available', 'unavailable', 'partial']
    cancellation_scope: Literal['future_steps_only'] = 'future_steps_only'
    remote_cancellation_confirmed: Literal[False] = False
    completion_scope: Literal['execution_only_not_business_coverage'] = 'execution_only_not_business_coverage'


def task_status(task_ref, kind, state, *, completed, total, unit, recovery=None):
    recovery = recovery or ('explicit_retry' if state == 'interrupted' else 'new_task' if state in {'failed', 'unavailable', 'budget_exhausted'}
                else 'advance' if state in {'queued', 'running', 'paused'} else 'none')
    terminal = state in {'cancelled', 'succeeded', 'unavailable', 'budget_exhausted'} or recovery == 'new_task'
    availability = ('available' if state == 'succeeded' else 'unavailable' if state == 'unavailable'
                    else 'partial' if completed else 'pending')
    return TaskStatus(task_ref=task_ref, kind=kind, state=state,
                      progress=TaskProgress(completed=completed, total=total, unit=unit),
                      terminal=terminal, execution_complete=state in {'succeeded', 'unavailable'},
                      recovery=recovery, delivery_availability=availability).model_dump()
