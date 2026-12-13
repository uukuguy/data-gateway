"""Task presets and temporary requirements for the validation client, not gateway semantics."""
import copy
import json
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from .contracts import StrictModel


class AnalysisRequirements(StrictModel):
    audience: str = '电网业务人员'
    scope: str | None = None
    period: str | None = None
    comparison: str | None = None
    focus: list[str] = Field(default_factory=list)


class DataRequirements(StrictModel):
    allow_synthetic: bool = False
    expected_data_environment: Literal['live_production', 'historical_copy', 'historical', 'synthetic', 'recorded_sample'] | None = None
    cache_mode: Literal['use', 'refresh', 'bypass'] = 'use'
    missing_data: str = '保留可用结果，明确缺口；不补造数据或把失败解释为零'

    @model_validator(mode='after')
    def check_environment(self):
        if self.expected_data_environment in ('synthetic', 'recorded_sample') and not self.allow_synthetic:
            raise ValueError('Sample environments require data.allow_synthetic=true')
        return self


class DeliveryRequirements(StrictModel):
    format: Literal['html', 'markdown'] = 'html'
    length: Literal['concise', 'standard', 'detailed'] = 'standard'
    language: str = 'zh-CN'
    max_chars: int | None = Field(default=None, ge=100, le=100000)
    required_sections: list[str] = Field(default_factory=lambda: ['结论', '依据与局限'])


class PresentationRequirements(StrictModel):
    theme: Literal['editorial', 'compact'] = 'editorial'
    charts: bool = True
    offline: bool = True


class TaskRequirements(StrictModel):
    analysis: AnalysisRequirements = Field(default_factory=AnalysisRequirements)
    data: DataRequirements = Field(default_factory=DataRequirements)
    delivery: DeliveryRequirements = Field(default_factory=DeliveryRequirements)
    presentation: PresentationRequirements = Field(default_factory=PresentationRequirements)
    additional_instructions: str = ''


def merge(base, overlay):
    combined = copy.deepcopy(base)
    for key, value in overlay.items():
        combined[key] = merge(combined[key], value) if isinstance(value, dict) and isinstance(combined.get(key), dict) else copy.deepcopy(value)
    return combined


def resolve_requirements(preset=None, temporary=None, overrides=None):
    result = merge(TaskRequirements().model_dump(), preset or {})
    result = merge(result, temporary or {})
    for assignment in overrides or []:
        key, separator, raw = assignment.partition('=')
        if not separator or not key:
            raise ValueError('Use a dotted path assignment such as delivery.format="markdown"')
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            value = raw
        current = result
        parts = key.split('.')
        for part in parts[:-1]:
            if not isinstance(current.get(part), dict):
                raise ValueError('Unknown requirement path: ' + key)
            current = current[part]
        current[parts[-1]] = value
    return TaskRequirements.model_validate(result)


def export_requirements(requirements, path, kind='prompt'):
    data = requirements.model_dump(mode='json')
    body = ('# 任务要求提示词草稿\n\n按以下任务要求执行用户问题。先通过MCP发现并确认数据口径，依据实际返回分析；'
            '保留数据缺口及来源，不将合成值当作真实业务事实。\n\n```json\n' + json.dumps(data, ensure_ascii=False, indent=2) + '\n```\n')
    if kind == 'skill':
        body = ('---\nname: grid-analysis-requirements\ndescription: 应用任务要求草稿；审阅后按需纳入应用技能库\n---\n\n'
                '# 应用任务技能草稿\n\n此文件尚未安装，需审阅并补充适用范围及验证方法。\n\n' + body)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding='utf-8')
