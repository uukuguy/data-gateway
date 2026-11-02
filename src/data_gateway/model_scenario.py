"""Bounded client-authored operating cases; values are never called measurements."""
from collections import Counter
import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)

    @model_validator(mode='before')
    @classmethod
    def no_boolean_numbers(cls, values):
        if isinstance(values,dict):
            for key,value in values.items():
                if isinstance(value,bool) and key not in {'closed','in_service'}:
                    raise ValueError('Boolean is not a numerical value: '+key)
        return values


class Injection(Input):
    id: str = Field(min_length=1,max_length=160)
    node_id: str = Field(min_length=1,max_length=160)
    p_mw: float
    q_mvar: float
    in_service: bool = True


class Generator(Injection):
    control: Literal['PQ','PV','Slack'] = 'PQ'
    vm_pu: float = Field(default=1.,gt=0,le=2)
    p_min_mw: float = 0
    p_max_mw: float = Field(gt=0)
    q_min_mvar: float
    q_max_mvar: float
    cost: float = Field(default=0,ge=0)

    @model_validator(mode='after')
    def limits(self):
        if self.p_min_mw>self.p_max_mw or self.q_min_mvar>self.q_max_mvar:
            raise ValueError('Inverted generator limits')
        if self.control!='Slack' and not self.p_min_mw<=self.p_mw<=self.p_max_mw:
            raise ValueError('Generator dispatch outside active power limits')
        if self.control=='PQ' and not self.q_min_mvar<=self.q_mvar<=self.q_max_mvar:
            raise ValueError('Generator dispatch outside reactive power limits')
        return self


class SwitchState(Input):
    id: str = Field(min_length=1,max_length=160)
    closed: bool = Field(strict=True)


class EquipmentState(Input):
    id: str = Field(min_length=1,max_length=160)
    in_service: bool = Field(strict=True)


class TransformerState(Input):
    id: str = Field(min_length=1,max_length=160)
    tap_ratio: float = Field(gt=0,le=2)


class ModelScenario(Input):
    name: str = Field(min_length=1,max_length=160)
    description: str = Field(default='',max_length=2000)
    loads: list[Injection] = Field(default_factory=list,max_length=100000)
    generators: list[Generator] = Field(default_factory=list,max_length=100000)
    switches: list[SwitchState] = Field(default_factory=list,max_length=100000)
    equipment: list[EquipmentState] = Field(default_factory=list,max_length=100000)
    transformers: list[TransformerState] = Field(default_factory=list,max_length=100000)

    @model_validator(mode='after')
    def unique(self):
        for key in ['loads','generators','switches','equipment','transformers']:
            rows=getattr(self,key)
            if any(n>1 for n in Counter(r.id for r in rows).values()):
                raise ValueError('Duplicate IDs in '+key)
        if {r.id for r in self.loads}&{r.id for r in self.generators}:
            raise ValueError('Load and generator IDs must be distinct')
        return self


def normalize_scenario(value):
    if value is None:return None
    return ModelScenario.model_validate(value).model_dump(mode='json')


def apply_scenario(model, scenario):
    """Resolve original nodes after reduction and require exactly one slack per island."""
    scenario=normalize_scenario(scenario)
    bus_ids={b['id'] for b in model['buses']}
    out={'loads':[],'slacks':[],'generators':[]}
    voltages={}
    for kind in ['loads','generators']:
        for row in scenario[kind]:
            node=row['node_id'];bus=model['node_map'].get(node)
            if bus not in bus_ids:raise ValueError('Scenario node unavailable in selected model: '+node)
            if not row['in_service']:continue
            entry={**row,'bus':bus,'origin':'client_scenario'}
            if kind=='generators' and row['control'] in {'PV','Slack'}:
                if bus in voltages and not math.isclose(voltages[bus],row['vm_pu']):
                    raise ValueError('Conflicting voltage setpoints on merged node: '+node)
                voltages[bus]=row['vm_pu']
            out['slacks' if kind=='generators' and row['control']=='Slack' else kind].append(entry)
    for island in model['islands']:
        if sum(r['bus'] in island for r in out['slacks'])!=1:
            raise ValueError('Each energized island requires exactly one explicit Slack generator')
    model['scenario']=out
    model['scenario_input']=scenario
    model['assumptions']=[r for r in model['assumptions'] if r['object_type']!='scenario']
    model['quality']['assumption_count']=len(model['assumptions'])
    model['quality']['operating_scenario_verified']=False
    model['quality']['scenario_origin']='client_scenario'
    return model


def validate_source_references(source, scenario):
    if scenario is None:return
    equipment=source['source_records']['equipment']
    switch_ids={r['ID'] for k in ['breakers','disconnectors','ground_disconnectors'] for r in equipment.get(k,[])}
    transformer_ids={r['ID'] for r in equipment.get('transformers',[])}
    branch_ids={r['id'] for r in source['lines']}|transformer_ids
    node_ids={r['id'] for r in source['buses']}
    for key,known in [('switches',switch_ids),('equipment',branch_ids),('transformers',transformer_ids)]:
        if {r['id'] for r in scenario[key]}-known:raise ValueError('Unknown '+key+' ID in scenario')
    for row in scenario['loads']+scenario['generators']:
        if row['node_id'] not in node_ids:raise ValueError('Unknown node in scenario: '+row['node_id'])
    raw={r['id']:r['source'] for r in source['lines']}
    raw.update({r['ID']:r for r in equipment.get('transformers',[])})
    for row in scenario['equipment']:
        if row['in_service'] and str(raw[row['id']].get('SYS_FLAG',''))=='1':
            raise ValueError('Source-disabled equipment cannot be enabled: '+row['id'])
