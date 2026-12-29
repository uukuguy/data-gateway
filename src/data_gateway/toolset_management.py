"""Instance registration revisions, atomic publication and reversible contract updates."""
from contextlib import contextmanager
from datetime import datetime, timezone
from copy import copy, deepcopy
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import time
from uuid import uuid4

from .atomic_files import atomic_write_json, atomic_write_text, sync_directory, write_exclusive_json
from .registration_contract import validate_contract, provider_contract
from .toolset_import import draft
from .toolset_runtime import ToolsetRuntime, provider_names


def digest(document):
    return hashlib.sha256(json.dumps(document,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()


class ActivationConflict(ValueError):
    """The catalog presented to the operator has changed."""


class ToolsetManagement:
    def __init__(self,gateway,state):
        self.gateway=gateway
        if hasattr(gateway, 'set_access_policy'):
            gateway.set_access_policy(
                provider_source_access_allowed=self.provider_source_access_allowed,
                published_tool_names=lambda: set(self.runtime.published),
                published_provider_tool_ids=self.published_provider_tool_ids,
            )
        else:
            gateway._provider_source_access_allowed=self.provider_source_access_allowed
            gateway._published_tool_names=lambda:set(self.runtime.published)
            gateway._published_provider_tool_ids=self.published_provider_tool_ids
        self.state=Path(state)/'toolset-management'
        self.active=self.state/'active.json'
        self.fingerprint=hashlib.sha256(gateway.catalog.settings.model_dump_json().encode()).hexdigest()
        self.tickets={}
        self.before_activate=None
        # A managed reload holds publish.lock until this process is serving.
        # Only interrupted writes require recovery. Recheck under the lock in
        # case a concurrent publisher finished before we acquired it.
        if (self.state/'publication-transaction.json').exists():
            with self._exclusive_publication():
                self._recover_publication()
        self.entries,self.policy=self._load_saved()
        self.runtime=self.build(self.entries)

    def published_provider_tool_ids(self, provider_id):
        runtime = getattr(self, 'runtime', None)
        if runtime is None:
            return set()
        return {
            tool.definition.tool_id
            for name in runtime.published
            if (tool := runtime.tools.get(name)) is not None
            and tool.provider_metadata.get('provider_id') == provider_id
        }

    def provider_source_access_allowed(self, provider_id):
        """Read the current published runtime, never a candidate or captured policy."""
        runtime=getattr(self,'runtime',None)
        if runtime is None:return False
        groups=[group for group in runtime.groups.values() if provider_id in provider_names(group)]
        return bool(groups) and not any(provider_names(group) & runtime.suspended_providers for group in groups)

    def _load_saved(self):
        entries=[];policy={'toolsets':{},'tools':{}}
        if not self.active.exists():return entries,policy
        document=json.loads(self.active.read_text())
        if document['base']!=self.fingerprint:
            raise ValueError('Saved registrations belong to a different base configuration')
        entries=document['entries']
        policy=document.get('policy',policy)
        for entry in entries:
            contract=validate_contract(json.loads(Path(entry['path']).read_text()))
            entry.setdefault('registration_id',contract['registration_id'])
            if entry.get('revision') is not None and entry['revision']!=digest(contract):
                raise ValueError('Stored registration revision checksum mismatch')
            entry.setdefault('revision',digest(contract))
        return entries,policy

    def _reload(self):
        """Read the saved publication inside the process lock. Memory is not the source of truth."""
        self.entries,self.policy=self._load_saved()
        self.runtime=self.build(self.entries)

    @contextmanager
    def _exclusive_publication(self):
        self.state.mkdir(parents=True,exist_ok=True)
        handle=open(self.state/'publish.lock','a+')
        try:
            fcntl.flock(handle.fileno(),fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(handle.fileno(),fcntl.LOCK_UN)
            handle.close()

    def build(self,entries):
        if not entries:return ToolsetRuntime(self.gateway,managed_policy=self.policy)
        gateway=copy(self.gateway);gateway.catalog=copy(self.gateway.catalog)
        if hasattr(gateway, 'reset_tool_contexts'):
            gateway.reset_tool_contexts()
        else:
            for attr in ('_default_tool_context', '_native_bus_tool_context', '_bound_dataset_tool_context', '_grid_facade'):
                gateway.__dict__.pop(attr, None)
        settings=self.gateway.catalog.settings.model_copy(deep=True)
        replacements={}
        for entry in entries:
            definitions=entry.get('connections',{})
            if 'connection_id' in entry:definitions={entry['connection_id']:entry['connection']}
            for key,value in definitions.items():
                if key in settings.tool_connections and settings.tool_connections[key]!=value:
                    raise ValueError('Connection identity collision')
                settings.tool_connections[key]=value
            identity=entry.get('registration_id')
            if identity is None:
                identity=validate_contract(json.loads(Path(entry['path']).read_text()))['registration_id']
            replacements[identity]=entry['path']
        gateway.catalog.settings=settings
        return ToolsetRuntime(gateway,replacements=replacements,managed_policy=self.policy)

    def documents(self):
        return {key:validate_contract(group.contract_document or provider_contract(group))
                for key,group in self.runtime.registrations.items()}

    @property
    def generation(self):
        # Runtime registrations are immutable until publication builds a new runtime.
        policy_revision = digest(self.policy)
        cached = getattr(self, '_generation_cache', None)
        if cached is None or cached[0] is not self.runtime or cached[1] != policy_revision:
            value = digest({'documents': self.documents(), 'policy': self.policy})
            self._generation_cache = (self.runtime, policy_revision, value)
        return self._generation_cache[2]

    def _incoming(self,document):
        normalized=validate_contract(document)
        documents=normalized.get('registrations',[normalized])
        current=self.documents()
        result=[]
        for doc in documents:
            identity=doc['registration_id']
            if doc.get('scope')=='partial':
                if identity not in current:raise ValueError('Partial import requires an existing registration')
                existing=deepcopy(current[identity])
                selected={t.get('id',t['name']):t for t in doc['tools']}
                tools=[]
                for tool in existing['tools']:
                    key=tool.get('id',tool['name'])
                    tools.append(selected.pop(key,tool))
                existing.update(doc);existing['tools']=tools+list(selected.values());doc=existing
            doc['scope']='complete'
            result.append(doc)
        return result

    def preview(self,document):
        current=self.documents();incoming=self._incoming(document)
        added=[];modified=[];removed=[];unchanged=[];renamed=[];changes=[];tool_changes=[]
        for doc in incoming:
            before=current.get(doc['registration_id'])
            old={t.get('id',t['name']):t for t in (before or {}).get('tools',[])}
            new={t.get('id',t['name']):t for t in doc['tools']}
            added.extend(t['name'] for key,t in new.items() if key not in old)
            removed.extend(t['name'] for key,t in old.items() if key not in new)
            for key in new.keys() & old.keys():
                (unchanged if old[key]==new[key] else modified).append(new[key]['name'])
                if old[key]!=new[key]:tool_changes.append({'id':key,'name':new[key]['name'],'fields':[field for field in sorted(set(old[key])|set(new[key])) if old[key].get(field)!=new[key].get(field)]})
                if old[key]['name']!=new[key]['name']:renamed.append({'id':key,'from':old[key]['name'],'to':new[key]['name']})
            changes.append({'registration_id':doc['registration_id'],'previous_revision':digest(before) if before else None,
                            'revision':digest(doc),'metadata_changed':before is not None and {k:v for k,v in before.items() if k!='tools'}!={k:v for k,v in doc.items() if k!='tools'}})
        # Moving a stable tool between classifications is not deleting that tool.
        incoming_names={t['name'] for doc in incoming for t in doc['tools']}
        removed=[name for name in removed if name not in incoming_names]
        return {'generation':self.generation,'added':sorted(added),'modified':sorted(modified),
                'removed':sorted(removed),'unchanged':sorted(unchanged),'renamed':renamed,'tool_changes':tool_changes,'registrations':changes}

    @staticmethod
    def _sync_directory(path):
        sync_directory(path)

    def _write_revision(self,path,document):
        if path.exists():
            if digest(validate_contract(json.loads(path.read_text())))!=path.stem:
                raise ValueError('Stored registration revision checksum mismatch')
            return
        write_exclusive_json(path,document,mode=0o600,indent=2,trailing_newline=True,sync_parent=True)
        self._sync_directory(path.parent.parent)

    def _recover_publication(self):
        """Roll back an interrupted two-file activation before loading runtime."""
        journal=self.state/'publication-transaction.json'
        if not journal.exists():
            return
        from .contract_publication import publication_path
        transaction=json.loads(journal.read_text(encoding='utf-8'))
        contract=publication_path()
        if transaction.get('contract_path') != str(contract.resolve()):
            raise ValueError('Interrupted publication belongs to another contract path')
        # Check ownership before restoring either file, including legacy journals.
        prior_active = transaction['active']
        if transaction.get('base', self.fingerprint) != self.fingerprint or (
            prior_active is not None and json.loads(prior_active)['base'] != self.fingerprint
        ):
            raise ValueError('Interrupted publication belongs to another base configuration')
        if transaction['contract'] is not None and not isinstance(transaction['contract'], str):
            raise ValueError('Invalid publication checkpoint')
        for path,key in ((self.active,'active'),(contract,'contract')):
            prior=transaction[key]
            if prior is None:
                path.unlink(missing_ok=True)
                if path.parent.exists():
                    sync_directory(path.parent)
            else:
                atomic_write_text(path,prior,mode=0o600,sync_parent=True)
        journal.unlink()
        sync_directory(self.state)

    def _commit_candidate(self,candidate,entries):
        if self.before_activate is None:
            prior = self.active.read_text(encoding='utf-8') if self.active.exists() else None
            try:
                self._write_active(entries)
            except BaseException:
                # An atomic replace can succeed before its parent sync fails.
                if prior is None:
                    self.active.unlink(missing_ok=True)
                    sync_directory(self.state)
                elif not self.active.exists() or self.active.read_text(encoding='utf-8') != prior:
                    atomic_write_text(self.active,prior,mode=0o600,sync_parent=True)
                raise
            return
        from .contract_publication import publication_path
        contract=publication_path()
        journal=self.state/'publication-transaction.json'
        self._recover_publication()
        transaction={'base':self.fingerprint,'contract_path':str(contract.resolve()),
                     'active':self.active.read_text(encoding='utf-8') if self.active.exists() else None,
                     'contract':contract.read_text(encoding='utf-8') if contract.exists() else None}
        atomic_write_json(journal,transaction,mode=0o600,sync_parent=True)
        try:
            self.before_activate(candidate)
            self._write_active(entries)
            journal.unlink()
            sync_directory(self.state)
        except BaseException:
            # A failed directory sync may follow a successful unlink. Restore
            # the rollback checkpoint before attempting either compensating write.
            if not journal.exists():
                atomic_write_json(journal,transaction,mode=0o600,sync_parent=True)
            self._recover_publication()
            raise

    def _write_active(self,entries):
        atomic_write_json(self.active,{'base':self.fingerprint,'entries':entries,'policy':self.policy},
                          mode=0o600,indent=2,trailing_newline=False,sync_parent=True)
        self._sync_directory(self.state.parent)

    def publish_contract(self,document,*,allow_removals=False,expected_generation=None,hold_new_toolsets=False):
        with self._exclusive_publication():
            self._recover_publication()
            current=(self.entries,self.policy,self.runtime)
            self._reload()
            if self.entries==current[0] and self.policy==current[1]:
                self.runtime=current[2]
            return self._publish_loaded(document,allow_removals=allow_removals,expected_generation=expected_generation,hold_new_toolsets=hold_new_toolsets)

    def _publish_loaded(self,document,*,allow_removals=False,expected_generation=None,hold_new_toolsets=False):
        if expected_generation is not None and expected_generation!=self.generation:
            raise ValueError('Registration changed; preview again before publishing')
        documents=self._incoming(document);preview=self.preview(document)
        if preview['removed'] and not allow_removals:raise ValueError('Tool removal requires explicit confirmation')
        current=self.documents()
        if all(current.get(d['registration_id'])==d for d in documents):return self.runtime
        self.state.mkdir(parents=True,exist_ok=True)
        entries=deepcopy(self.entries);staging=[];previous_policy=self.policy
        try:
            if hold_new_toolsets:
                from .gateway_contracts import is_provider_global_document
                updated=deepcopy(self.policy);mutated=False
                for doc in documents:
                    # A new business or fallback toolset stays out of the callable catalog until admitted.
                    # A provider's global toolset opens with the provider and is not held.
                    if is_provider_global_document(doc):
                        continue
                    if doc['registration_id'] not in current and doc['id'] not in self.runtime.groups and doc['id'] not in updated['toolsets']:
                        updated['toolsets'][doc['id']]=False;mutated=True
                if mutated:self.policy=updated
            existing_providers={(group.metadata or {}).get('provider_id') or group.provider for group in self.runtime.groups.values()}
            introduced=list(dict.fromkeys(doc.get('metadata',{}).get('provider_id') or doc['provider'] for doc in documents))
            new_providers=[key for key in introduced if key not in existing_providers and key not in self.policy.get('provider_lifecycle',{})]
            if new_providers:
                self.policy=deepcopy(self.policy)
                for key in new_providers:
                    self._record_provider_event(self.policy,key,self.policy.get('providers',{}).get(key) is not False)
            for doc in documents:
                identity=doc['registration_id'];revision=digest(doc)
                path=self.state/(uuid4().hex+'.staged.json')
                fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
                with os.fdopen(fd,'w',encoding='utf-8') as handle:
                    handle.write(json.dumps(doc,ensure_ascii=False,indent=2)+'\n')
                staging.append(path)
                entry={'registration_id':identity,'revision':revision,'connections':doc.get('connections',{}),'path':str(path.resolve())}
                index=next((i for i,e in enumerate(entries) if e.get('registration_id')==identity),None)
                if index is None:entries.append(entry)
                else:entries[index]=entry
            candidate=self.build(entries)
            # Preserve a default installation's original revision before its first override.
            for doc in documents:
                before=current.get(doc['registration_id'])
                for revision_document in ([before] if before else [])+[doc]:
                    folder=self.revision_folder(revision_document['registration_id']);folder.mkdir(parents=True,exist_ok=True)
                    path=folder/(digest(revision_document)+'.json')
                    self._write_revision(path,revision_document)
            for entry in entries:
                if entry['path'] in {str(p.resolve()) for p in staging}:
                    target=self.revision_folder(entry['registration_id'])/(entry['revision']+'.json')
                    entry['path']=str(target.resolve())
            # Cleanup must not raise after the durable commit but before runtime swap.
            while staging:
                staging[-1].unlink(missing_ok=True)
                staging.pop()
            self._commit_candidate(candidate,entries)
        except BaseException:
            self.policy=previous_policy
            raise
        finally:
            for path in staging:path.unlink(missing_ok=True)
        self.entries=entries;self.runtime=candidate
        return candidate

    def set_activation(self,*,enabled,toolset_id=None,tool_name=None,provider_id=None,expected_generation=None):
        with self._exclusive_publication():
            self._recover_publication()
            prior=(self.entries,self.policy,self.runtime)
            self._reload()
            if self.entries==prior[0] and self.policy==prior[1]:
                self.runtime=prior[2]
            if expected_generation is not None and expected_generation != self.generation:
                raise ActivationConflict('上线状态或工具配置已变化，请刷新后重新确认。')
            return self._activate_loaded(enabled=enabled,toolset_id=toolset_id,tool_name=tool_name,provider_id=provider_id)

    def _provider_record(self, token):
        matched = [group for group in self.runtime.groups.values() if token in provider_names(group)]
        if not matched:
            raise ValueError('Unknown provider')
        canonical = {(group.metadata or {}).get('provider_id') or group.provider for group in matched}
        if len(canonical) != 1:
            raise ValueError('Ambiguous provider')
        aliases = set()
        for group in matched:
            aliases.update(provider_names(group))
        return canonical.pop(), aliases

    @staticmethod
    def _record_provider_event(policy, provider_id, enabled):
        history=policy.setdefault('provider_lifecycle',{})
        orders=[value for record in history.values() for key,value in record.items()
                if key in {'online_order','offline_order'} and type(value) is int]
        sequence=max(orders,default=0)+1
        event='online' if enabled else 'offline'
        record=history.setdefault(provider_id,{})
        record[event+'_at']=datetime.fromtimestamp(time.time(),timezone.utc).isoformat()
        record[event+'_order']=sequence

    def _activate_loaded(self,*,enabled,toolset_id=None,tool_name=None,provider_id=None):
        if type(enabled) is not bool or sum(x is not None for x in (toolset_id,tool_name,provider_id))!=1:
            raise ValueError('Choose one activation target and an explicit boolean')
        updated=deepcopy(self.policy)
        if provider_id is not None:
            canonical, aliases = self._provider_record(provider_id)
            groups=[group for group in self.runtime.groups.values() if provider_names(group) & aliases]
            if enabled and not any(tool.availability.get('status')!='not_configured' for group in groups for tool in group.tools):
                raise ValueError('提供方未就绪：连接或必要能力未配置，请先完成配置再上线。')
            providers = {key: value for key, value in (updated.get('providers') or {}).items() if key not in aliases}
            if enabled is False:
                providers[canonical] = False
            updated['providers'] = providers
            was_enabled=not bool(aliases & self.runtime.suspended_providers)
            if was_enabled != enabled:self._record_provider_event(updated,canonical,enabled)
        elif toolset_id is not None:
            if toolset_id not in self.runtime.groups:raise ValueError('Unknown toolset')
            group=self.runtime.groups[toolset_id]
            if enabled and not any(tool.availability.get('status')!='not_configured' for tool in group.tools):
                raise ValueError('工具集未就绪：连接、必要能力或工具定义未准备好，暂不能开通。')
            if self.runtime.provider_global(toolset_id):
                raise ValueError('全局工具集随提供方开通，不能单独开通或停用')
            updated['toolsets'][toolset_id]=enabled
        else:
            if tool_name not in self.runtime.tools:raise ValueError('Unknown tool')
            tool=self.runtime.tools[tool_name]
            if enabled and tool.availability.get('status')=='not_configured':
                raise ValueError('工具未就绪：必要连接或能力未配置，暂不能开通。')
            if enabled is False and self.runtime.provider_global(tool.definition.toolset_id):
                raise ValueError('全局工具集随提供方开通，不能停用')
            updated['tools'][tool.definition.tool_id]=enabled
        previous=self.policy;self.policy=updated
        try:
            candidate=self.build(self.entries)
            self.state.mkdir(parents=True,exist_ok=True)
            self._commit_candidate(candidate,self.entries)
        except BaseException:
            self.policy=previous;raise
        self.runtime=candidate
        return candidate

    def export_contract(self,*,registration_id=None,toolset_id=None,tool_name=None):
        if sum(x is not None for x in (registration_id,toolset_id,tool_name))!=1:raise ValueError('Choose one export scope')
        documents=self.documents()
        if registration_id is not None:
            if registration_id not in documents:raise ValueError('Unknown registration')
            return deepcopy(documents[registration_id])
        if tool_name is not None:
            tool=self.runtime.tools.get(tool_name)
            if tool is None:raise ValueError('Unknown tool')
            doc=deepcopy(documents[tool.registration_id]);doc['scope']='partial'
            doc['tools']=[t for t in doc['tools'] if t.get('id',t['name'])==tool.definition.tool_id]
            return doc
        selected=[deepcopy(d) for d in documents.values() if d['id']==toolset_id]
        if not selected:raise ValueError('Unknown toolset')
        return selected[0] if len(selected)==1 else {'contract_version':1,'registrations':selected}

    def revision_folder(self,registration_id):
        return self.state/'revisions'/hashlib.sha256(registration_id.encode()).hexdigest()

    def revision_document(self,registration_id,revision):
        self.history(registration_id)
        if not re.fullmatch(r'[0-9a-f]{64}',revision):raise ValueError('Invalid revision identity')
        path=self.revision_folder(registration_id)/(revision+'.json')
        if not path.is_file():raise ValueError('Unknown revision')
        document=validate_contract(json.loads(path.read_text()))
        if digest(document)!=revision:raise ValueError('Stored registration revision checksum mismatch')
        return document

    def history(self,registration_id):
        if not re.fullmatch(r'[A-Za-z0-9_.:-]{1,160}',registration_id):raise ValueError('Invalid registration identity')
        folder=self.revision_folder(registration_id)
        result=[]
        for path in sorted(folder.glob('*.json'),key=lambda p:p.stat().st_mtime_ns):
            doc=json.loads(path.read_text());result.append({'revision':path.stem,'version':doc['version'],'tools':[t['name'] for t in doc['tools']]})
        return result

    def rollback(self,registration_id,revision,*,allow_removals=False,expected_generation=None):
        self.history(registration_id)
        if not re.fullmatch(r'[0-9a-f]{64}',revision):raise ValueError('Invalid revision identity')
        return self.publish_contract(self.revision_document(registration_id,revision),allow_removals=allow_removals,expected_generation=expected_generation)

    def remember(self,connection,tools):
        self.tickets={k:v for k,v in self.tickets.items() if time.monotonic()-v['created']<900}
        if len(self.tickets)>=16:raise ValueError('Too many pending discoveries')
        key=uuid4().hex;self.tickets[key]={'connection':connection,'tools':tools,'created':time.monotonic()};return key

    def publish(self,request):
        ticket=self.tickets.get(request['ticket'])
        if ticket is None or time.monotonic()-ticket['created']>900:raise ValueError('Discovery expired; discover again')
        connection_id=request['connection_id']
        if not re.fullmatch(r'[A-Za-z0-9_.-]{1,128}',connection_id):raise ValueError('Invalid connection identity')
        doc=draft(ticket['tools'],connection_id=connection_id,selections=request['selections'],toolset_id=request['toolset_id'],
            title=request['title'],description=request['description'],provider=request['provider'],version=request['version'],
            environment_id=self.gateway.catalog.settings.data_environment,extend=request.get('extend',False))
        doc['registration_id']='mcp:'+connection_id+':'+request['toolset_id'];doc['connections']={connection_id:ticket['connection']}
        candidate=self.publish_contract(doc,allow_removals=request.get('allow_removals',False),expected_generation=request.get('generation'),hold_new_toolsets=request.get('hold_new_toolsets',False))
        self.tickets.pop(request['ticket'],None)
        return candidate
