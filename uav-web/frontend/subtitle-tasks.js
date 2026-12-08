(() => {
  window.createSubtitleTasks = ({settings, request, root=document}={}) => {
    const api = request || (async (method,path,body) => {
      const response=await fetch(path,{method,headers:body?{'Content-Type':'application/json'}:undefined,body:body?JSON.stringify(body):undefined});
      const data=await response.json(); if(!response.ok||data.success===false)throw new Error(data.error||'字幕操作失敗'); return data;
    });
    const state={videos:[],videoErrors:[],videoPartial:false,videoNotice:null,tasks:[],publications:[],results:[],selected:new Set(),activeVideo:null,preview:null};
    let submitting=false,resultsRequest=0,refreshInFlight=null,videoScanInFlight=null,indexRequest=0;
    let pendingTaskRender=false,pendingResultsRender=false;
    let libraryVideo=null, libraryTrigger=null, libraryResult=null, libraryTrackKey=null, libraryTrackUrls=[];
    let libraryTrackRequest=0;
    let libraryCaptionLanguage=null;
    let activeFolder=null,currentJobs=[],submitNotice='',indexSearch=false;
    const byId=id=>root.getElementById(id), el=(tag,text='',cls='')=>{const node=root.createElement(tag);node.textContent=text;if(cls)node.className=cls;return node;};
    function addSnapshotDetails(container,entries,label='檢視設定快照'){
      const details=el('details','','text-xs text-gray-400');const summary=el('summary',label,'cursor-pointer');details.append(summary);
      const pre=el('pre','','mt-2 whitespace-pre-wrap break-all font-mono');const lines=[];
      for(const [stage,snapshot] of entries){const profile=snapshot?.profile||{};lines.push(`${stage} · 快照 ${snapshot?.snapshot_id||'未提供'}`,`顯示名稱：${profile.display_name||'未命名'}`,`服務：${profile.provider||'未知'}`,`模型：${profile.model||'未知'}`,`Base URL：${profile.base_url||'未提供'}`,`參數：${JSON.stringify(profile.parameters||{})}`,`階段能力：${(profile.capabilities||[]).join('、')||'未提供'}`);}
      pre.textContent=lines.join('\n');details.append(pre);details.addEventListener('toggle',()=>{if(details.open)return;queueMicrotask(()=>{if(container.closest('#subtitle-task-list')&&pendingTaskRender)renderTasks();if(container.closest('#subtitle-results')&&pendingResultsRender)renderResults();});});container.append(details);
    }
    const status=(message,error=false)=>{const node=byId('subtitle-error');if(node){node.textContent=message;node.setAttribute('role',error?'alert':'status');}const dialogNode=byId('subtitle-redo-dialog')?.open?byId('subtitle-redo-error'):byId('subtitle-confirm-dialog')?.open?byId('subtitle-confirm-error'):null;if(dialogNode){dialogNode.textContent=message;dialogNode.setAttribute('role',error?'alert':'status');}};
    const requestBody=()=>settings.downloadRequest();
    const busyActions=new Set();
    const stageLabels={vad:'語音區間',asr:'語音辨識',correction:'字幕校正',translation:'字幕翻譯'};
    const statusLabels={queued:'排隊中',running:'處理中',retry_wait:'等待重試',cancelling:'取消中',waiting_for_resume:'等待手動續跑',completed:'已完成',failed:'失敗',cancelled:'已取消'};
    const languageLabels={ja:'日文',en:'英文','zh-TW':'繁體中文'};
    const libraryPhases={model:'準備辨識模型',audio:'擷取影片音訊',transcribe:'語音辨識',transcribe_ja:'日文語音辨識',subtitle_source:'確認日文字幕來源',save:'儲存字幕',
      asr_tail_retry:'辨識片段重試',asr_cached:'沿用辨識片段',translation_model:'準備翻譯模型',translate_zh:'字幕翻譯',saving:'儲存字幕'};
    const sourceLabels={history:'下載歷史',configured:'影片目錄',smb:'NAS'};
    const publicationLabels={published:'已發布',failed:'儲存失敗',publishing:'發布中',not_requested:'未要求發布'};
    const label=(map,value,fallback='')=>map[value]||fallback||value||'—';
    function readableDate(value){const numeric=typeof value==='number'?value:Number(value);if(!Number.isFinite(numeric)||numeric<=0)return '';try{return new Intl.DateTimeFormat('zh-TW',{dateStyle:'medium',timeStyle:'short'}).format(new Date(numeric*1000));}catch{return '';}}
    function restoreFailedDialogActionFocus(dialogId,button,wasFocused){
      const dialog=byId(dialogId);if(!wasFocused||!button||!dialog?.open)return;
      const active=root.activeElement;
      if(active===root.body||active===dialog||active===button)button.focus();
    }
    function liveTaskTitle(task){const source=state.videos.find(video=>video.video_id===task.video_id);const profile=task.profile_snapshots?.[task.current_stage]?.profile;const stage=task.current_stage?label(stageLabels,task.current_stage):(['completed','failed','cancelled'].includes(task.status)?'':'等待階段');return `${source?.title||source?.name||task.video_id} · ${label(statusLabels,task.status,'未知狀態')}${stage?` · ${stage}`:''}${task.current_language?` / ${label(languageLabels,task.current_language)}`:''}${profile?` · ${profile.display_name?`${profile.display_name} · `:''}${profile.provider||'未知服務'} / ${profile.model||'未知模型'}`:''}`;}
    function updateFocusedTaskFields(){const box=byId('subtitle-task-list');if(!box)return;for(const task of state.tasks){const row=[...box.querySelectorAll('article[data-task-id]')].find(item=>item.dataset.taskId===task.task_id);if(!row)continue;const title=row.querySelector('[data-task-live-title]'),progress=row.querySelector('[data-task-live-progress]'),error=row.querySelector('[data-task-live-error]');if(title)title.textContent=liveTaskTitle(task);if(progress)progress.textContent=task.progress!=null?`進度 ${task.progress}%`:'排隊等待';if(error){error.textContent=task.error?`錯誤：${task.error}`:'';error.hidden=!task.error;}for(const line of row.querySelectorAll('[data-task-publication-language]')){const entry=task.publish_status?.[line.dataset.taskPublicationLanguage];if(entry)line.textContent=`輸出 ${label(languageLabels,line.dataset.taskPublicationLanguage)}：${label(publicationLabels,entry.status)}${entry.error?` · ${entry.error}`:''}`;}}}
    function renderVideos(){
      const box=byId('subtitle-videos'); if(!box||box.contains(root.activeElement))return;
      box.replaceChildren();
      if(!state.videos.length){box.append(el('p','目前找不到可處理的影片。影片會從下載歷史與已設定的影片目錄載入。','text-sm text-gray-400'));return;}
      const searchText=value=>String(value||'').normalize('NFKC').toLowerCase();
      const query=searchText(byId('subtitle-video-search')?.value).trim().split(/\s+/).filter(Boolean);
      const groups=new Map();
      for(const video of state.videos){
        const folder=video.folder||'根目錄';
        const storage=video.source==='smb'?'NAS／SMB':'本機';
        const groupName=`${storage} · ${folder}`;
        if(!groups.has(groupName))groups.set(groupName,[]);
        groups.get(groupName).push(video);
      }
      const folders=byId('subtitle-folders');
      if(folders){
        const sorted=[...groups].sort(([a],[b])=>Number(b.startsWith('NAS'))-Number(a.startsWith('NAS'))||a.localeCompare(b,'zh-Hant'));
        if(!groups.has(activeFolder))activeFolder=sorted[0]?.[0];
        folders.replaceChildren(el('h5','資料夾','px-1 text-sm font-semibold text-white'));
        for(const [name,videos] of sorted){
          const button=el('button',`${name} · ${videos.length}`,'min-h-12 w-full break-words rounded-lg border border-[#3e3e4e] px-3 py-2 text-left text-sm aria-pressed:bg-[#42344d]');
          button.type='button';
          button.setAttribute('aria-pressed',String(name===activeFolder&&!query.length));
          button.addEventListener('click',()=>{activeFolder=name;byId('subtitle-video-search').value='';renderVideos();[...folders.querySelectorAll('button')].find(item=>item.getAttribute('aria-pressed')==='true')?.focus();});
          folders.append(button);
        }
      }
      let shown=0;
      for(const [folder,entries] of groups){
        if(folders&&!query.length&&!indexSearch&&folder!==activeFolder)continue;
        const videos=indexSearch?entries:entries.filter(video=>query.every(word=>searchText([video.title,video.name,video.code].join(' ')).includes(word)));
        if(!videos.length)continue;
        shown+=videos.length;
        const group=el('section','','space-y-2');
        group.append(el('h5',folder,'break-words px-2 text-xs font-medium text-gray-400'));
        for(const video of videos){
          const row=el('div','','flex flex-wrap items-center gap-2 rounded-lg border border-[#3e3e4e] p-2');
          const choice=el('label','','flex min-w-0 grow basis-44 items-start gap-2 p-1');
          const title=video.title||video.name||'未命名影片';
          const check=el('input');check.type='checkbox';check.value=video.video_id;check.dataset.testid=`subtitle-video-${video.video_id}`;check.checked=state.selected.has(video.video_id);check.className='mt-1 h-5 w-5 accent-brand-600';
          check.addEventListener('change',()=>{check.checked?state.selected.add(video.video_id):state.selected.delete(video.video_id);});
          choice.append(check,el('span',`${title}${video.subtitle_status==='missing'?' · 缺繁中字幕':''}${video.stale?' · 結果過期':''}`,'min-w-0 break-words text-sm'));
          const preview=el('button','預覽與翻譯','min-h-10 shrink-0 rounded border border-[#3e3e4e] px-2 text-xs');
          preview.type='button';
          preview.setAttribute('aria-label',`預覽與翻譯：${title}`);
          preview.setAttribute('aria-controls','subtitle-library-player');
          preview.addEventListener('click',()=>openLibraryVideo(video,preview));
          const versions=el('button','字幕版本','min-h-10 shrink-0 rounded border border-[#3e3e4e] px-2 text-xs');
          versions.type='button';versions.setAttribute('aria-label',`字幕版本：${title}`);
          versions.addEventListener('click',()=>{byId('subtitle-result-video').value=video.video_id;loadResults(video.video_id);byId('subtitle-results').scrollIntoView({block:'start'});});
          const redoButton=el('button','重做階段','min-h-10 shrink-0 rounded border border-[#3e3e4e] px-2 text-xs');
          redoButton.type='button';redoButton.setAttribute('aria-label',`重做階段：${title}`);
          redoButton.addEventListener('click',()=>openRedo({video_id:video.video_id}));
          const actions=el('div','','flex flex-wrap gap-2');
          actions.append(preview,versions,redoButton);
          row.append(choice,actions);
          group.append(row);
        }
        box.append(group);
      }
      if(!shown)box.append(el('p','找不到符合的影片。','text-sm text-gray-400'));
    }
    function applyLibraryCaption(){
      const media=byId('subtitle-library-video');
      const selector=byId('subtitle-library-caption');
      const tracks=[...media.querySelectorAll('track')];
      const language=libraryCaptionLanguage??'zh-TW';
      for(const track of tracks)track.track.mode=track.srclang===language?'showing':'disabled';
      if(!selector)return;
      selector.replaceChildren(new Option('關閉字幕',''),...tracks.map(track=>new Option(track.label,track.srclang)));
      selector.value=tracks.some(track=>track.srclang===language)?language:'';
      selector.disabled=!tracks.length;
    }
    function bindLibraryCaption(){
      const media=byId('subtitle-library-video');
      if(!media||byId('subtitle-library-caption'))return;
      const label=el('label','顯示字幕','flex flex-wrap items-center gap-2 text-sm text-gray-200');
      const selector=el('select','','min-h-10 rounded border border-[#535366] bg-[#282832] px-3');
      selector.id='subtitle-library-caption';
      selector.append(new Option('關閉字幕',''));
      selector.disabled=true;
      label.append(selector);
      media.after(label);
      selector.addEventListener('change',()=>{
        libraryCaptionLanguage=selector.value;
        applyLibraryCaption();
      });
      media.textTracks.addEventListener('change',()=>{
        const showing=[...media.textTracks].filter(track=>track.mode==='showing');
        const preferred=libraryCaptionLanguage??'zh-TW';
        const active=showing.find(track=>track.language===preferred)||showing[0];
        if(showing.length>1){
          for(const track of showing)if(track!==active)track.mode='disabled';
        }
        selector.value=active?.language||'';
      });
    }
    function setLibraryTracks(key){
      const media=byId('subtitle-library-video');
      libraryTrackRequest++;
      libraryTrackKey=key;
      media.replaceChildren();
      for(const url of libraryTrackUrls)URL.revokeObjectURL(url);
      libraryTrackUrls=[];
      applyLibraryCaption();
    }
    function appendLibraryTrack(language,src,labelText){
      const media=byId('subtitle-library-video');
      const previous=[...media.querySelectorAll('track')].find(track=>track.srclang===language);
      const track=el('track');
      track.kind='subtitles';
      track.srclang=language;
      track.label=labelText;
      track.src=src;
      track.default=language===(libraryCaptionLanguage??'zh-TW');
      track.addEventListener('error',()=>{
        if(track.isConnected&&track.track.mode==='showing')byId('subtitle-library-error').textContent=
          `${languageLabels[language]}字幕無法載入，請重新開啟字幕結果。`;
      });
      if(previous)previous.replaceWith(track);
      else media.append(track);
      applyLibraryCaption();
    }
    function openLibraryVideo(video,trigger,result=null){
      const player=byId('subtitle-library-player'), media=byId('subtitle-library-video');
      if(!player||!media)return;
      libraryVideo=video;
      libraryTrigger=trigger;
      libraryResult=result;
      setLibraryTracks(null);
      player.hidden=false;
      const title=byId('subtitle-library-title');
      title.textContent=video.title||video.name||'影片預覽';
      byId('subtitle-library-error').textContent='';
      media.src=`/api/subtitles/videos/${encodeURIComponent(video.video_id)}/media`;
      updateLibraryStatus();
      title.focus();
    }
    function closeLibraryVideo(){
      if(!libraryVideo)return;
      const media=byId('subtitle-library-video');
      libraryVideo=null;
      media.pause();
      media.removeAttribute('src');
      setLibraryTracks(null);
      media.load();
      byId('subtitle-library-player').hidden=true;
      if(libraryTrigger?.isConnected)libraryTrigger.focus();
      else byId('subtitle-video-search')?.focus();
    }
    function mediaTime(seconds){
      const value=Math.floor(seconds);
      return `${Math.floor(value/60)}:${String(value%60).padStart(2,'0')}`;
    }
    function addCompletedLibraryTracks(task){
      const request=libraryTrackRequest;
      for(const language of ['ja','zh-TW']){
        const path=`/api/subtitles/tasks/${encodeURIComponent(task.task_id)}/tracks/${encodeURIComponent(language)}`;
        api('GET',path).then(result=>{
          if(libraryTrackRequest!==request||typeof result.vtt!=='string')return;
          const url=URL.createObjectURL(new Blob([result.vtt],{type:'text/vtt'}));
          libraryTrackUrls.push(url);
          appendLibraryTrack(language,url,`${languageLabels[language]}（${task.trial_seconds?'試翻':'本次結果'}）`);
        }).catch(error=>{
          if(libraryTrackRequest===request)byId('subtitle-library-error').textContent=`字幕預覽載入失敗：${error.message}`;
        });
      }
    }
    function updateLibraryStatus(){
      if(!libraryVideo)return;
      const videoId=libraryVideo.video_id;
      const tasks=state.tasks.filter(task=>task.video_id===videoId&&task.library_translation)
        .sort((a,b)=>(b.created_at??0)-(a.created_at??0));
      const latest=tasks[0];
      const lastCompleted=tasks.find(task=>task.task_id===libraryResult&&task.status==='completed')
        ||tasks.find(task=>task.status==='completed');
      const video=state.videos.find(item=>item.video_id===videoId)||libraryVideo;
      const trackKey=JSON.stringify([videoId,lastCompleted?.task_id,video.subtitle_languages]);
      if(trackKey!==libraryTrackKey){
        setLibraryTracks(trackKey);
        for(const language of ['zh-TW','ja']){
          if(!video.subtitle_languages?.includes(language))continue;
          appendLibraryTrack(language,`/api/subtitles/videos/${encodeURIComponent(videoId)}/tracks/${encodeURIComponent(language)}`,languageLabels[language]);
        }
        if(lastCompleted)addCompletedLibraryTracks(lastCompleted);
      }
      const progress=byId('subtitle-library-stage-progress');
      const timeline=byId('subtitle-library-timeline');
      const position=byId('subtitle-library-position');
      const phase=byId('subtitle-library-phase');
      const percent=latest?.stage_progress??latest?.progress;
      const phaseName=libraryPhases[latest?.phase]||stageLabels[latest?.current_stage];
      const details=[phaseName&&latest?.status==='running'?phaseName:'',
        Number.isFinite(percent)?`階段進度 ${percent}%`:'',
        Number.isFinite(latest?.processed_cues)?`已翻譯 ${latest.processed_cues}／${latest.total_cues} 句`:'',
        latest?.error];
      const elapsed=latest?.status==='running'&&Number.isFinite(latest.created_at)
        ? `已提交 ${mediaTime(Math.max(0,Date.now()/1000-latest.created_at))}`:'';
      const message=latest?[latest.trial_seconds?'試翻':'整部翻譯',label(statusLabels,latest.status),...details,
        Number.isFinite(percent)?'':elapsed].filter(Boolean).join(' · '):'尚未啟動翻譯';
      if(phase.textContent!==message)phase.textContent=message;
      progress.hidden=!Number.isFinite(percent);
      if(!progress.hidden)progress.value=percent;
      const processed=latest?.processed_seconds;
      const duration=byId('subtitle-library-video').duration;
      timeline.hidden=!Number.isFinite(processed)||!Number.isFinite(duration)||duration<=0;
      if(!timeline.hidden){
        const positionSeconds=Math.min(processed,duration);
        timeline.max=duration;
        timeline.value=positionSeconds;
        position.textContent=`已處理至 ${mediaTime(positionSeconds)}／${mediaTime(duration)}（影片時間軸 ${Math.floor(positionSeconds/duration*100)}%）`;
      }else{
        position.textContent=Number.isFinite(processed)?`已處理至 ${mediaTime(processed)}`:'';
      }
      const working=tasks.some(task=>['queued','running','retry_wait','cancelling','waiting_for_resume'].includes(task.status));
      for(const id of ['subtitle-library-trial','subtitle-library-full']){
        const button=byId(id);
        button.disabled=working||busyActions.has(`library:${videoId}`);
      }
    }
    function taskFlow(task){
      const server='部署伺服器';
      const pending='waiting';
      const completed=task.completed||[];
      const publication=Object.values(task.publish_status||{});
      const outputFailed=publication.some(entry=>entry.status==='failed');
      const outputRequested=task.library_translation?!task.trial_seconds:!!task.output_languages?.length;
      const nodes=[{id:'queue',title:'接收與排隊',where:server,status:task.status==='queued'?'queued':'completed'}];
      const persistedStage=task.failure_stage||task.current_stage;
      const flowStages={prepare:'source',audio:'source',save:'output',publish:'output'};
      let active=flowStages[persistedStage]||persistedStage;
      const phase=libraryPhases[task.phase];
      if(task.library_translation){
        let source=task.library_source;
        const recognitionPhase=['audio','model','transcribe','transcribe_ja','asr_tail_retry','asr_cached'].includes(task.phase);
        if(!source&&recognitionPhase)source='asr';
        if(!task.failure_stage&&(!active||(persistedStage==='translation'&&recognitionPhase))){
          if(recognitionPhase)active=task.phase==='audio'?'source':'asr';
          else if(['saving','save'].includes(task.phase))active='output';
          else if(['translation_model','translate_zh'].includes(task.phase))active='translation';
          else if(!active&&task.status==='running')active='source';
        }
        const translated=task.status==='completed'||active==='output';
        const recognitionServices={speaches:'同機語音辨識服務 · Speaches',loopback:'同機語音辨識服務',native:'部署伺服器本機模型'};
        const asrDone=source==='asr'&&(active==='translation'||translated);
        nodes.push(
          {id:'source',title:source==='existing_srt'?'讀取日文 SRT':source==='asr'?'擷取影片音訊':'確認日文字幕來源',where:server,
            status:source==='existing_srt'||(source==='asr'&&active!=='source')||translated?'completed':pending},
          {id:'asr',title:'日文語音辨識',where:recognitionServices[task.library_asr_service]||'部署環境的語音辨識服務',
            status:source==='existing_srt'?'skipped':asrDone?'completed':translated?'unknown':pending},
          {id:'translation',title:'翻譯繁中',where:`${server} · FuguMT／OPUS-MT`,status:translated?'completed':pending},
        );
      }else{
        const stages=task.selected_stages||[];
        if(task.status==='failed'&&!active)active=stages.find(stage=>task.error?.startsWith(`${stage} 階段`));
        if(!active){
          const allDone=stages.length&&stages.every(stage=>completed.some(key=>key.startsWith(`${stage}:`)));
          if(task.status==='running'){
            if(allDone)active='output';
            else if(!completed.length)active='source';
          }
        }
        const prepared=(active&&active!=='source')||completed.length||task.status==='completed';
        nodes.push({id:'source',title:'準備影片與字幕輸入',where:server,status:prepared?'completed':pending});
        const providerNames={localai:'LocalAI',openai:'OpenAI',anthropic:'Anthropic',gemini:'Gemini',ollama:'Ollama',lmstudio:'LM Studio','openai-compatible':'OpenAI 相容服務'};
        for(const stage of Object.keys(stageLabels)){
          const snapshot=task.profile_snapshots?.[stage]||task.profile_snapshots?.text;
          const profile=snapshot?.profile;
          const endpoint=[providerNames[profile?.provider]||profile?.provider,profile?.model].filter(Boolean).join('／');
          const keys=stage==='translation'?(task.target_languages||[]).map(language=>`translation:${language}`):[`${stage}:`];
          const done=keys.length&&keys.every(key=>completed.includes(key));
          nodes.push({id:stage,title:stageLabels[stage],where:endpoint?`設定檔服務 · ${endpoint}`:'設定檔指定的服務',
            status:!stages.includes(stage)?'skipped':done||task.status==='completed'?'completed':pending});
        }
      }
      nodes.push({id:'output',title:outputRequested?'儲存與發布字幕':'儲存字幕結果',where:server,
        status:outputFailed?'failed':task.status==='completed'?'completed':pending,
        error:publication.find(entry=>entry.status==='failed')?.error});
      const current=nodes.find(node=>node.id===active);
      if(!current&&task.status==='waiting_for_resume')nodes[0].status='paused';
      if(current){
        const statuses={running:'running',retry_wait:'retry_wait',failed:'failed',waiting_for_resume:'paused',cancelling:'cancelling',cancelled:'cancelled'};
        if(statuses[task.status]&&current.status!=='skipped'){
          current.status=task.phase==='asr_tail_retry'&&task.status==='running'?'retry_wait':statuses[task.status];
          if(task.status==='running')current.phase=phase;
          if(task.status==='failed')current.error=task.error;
          current.percent=task.stage_progress??task.progress;
        }
      }
      return nodes;
    }
    function renderTaskFlows(panel,list){
      let container=panel.querySelector('[data-subtitle-task-flows]');
      if(!container){
        container=el('div','','space-y-3');
        container.dataset.subtitleTaskFlows='';
        panel.insertBefore(container,byId('subtitle-current-job-queue'));
      }
      const taskLabels={queued:'排隊中',waiting:'等待中',running:'處理中',retry_wait:'等待重試',paused:'等待手動續跑',cancelling:'取消中',
        cancelled:'已取消',failed:'失敗',completed:'已完成',skipped:'已略過',unknown:'既有任務未記錄'};
      const flows=list.map(task=>{
        const video=state.videos.find(item=>item.video_id===task.video_id);
        return {id:task.task_id,title:video?.title||video?.name||task.video_id,nodes:taskFlow(task)};
      });
      const signature=JSON.stringify(flows);
      if(container.dataset.flowSignature===signature)return;
      container.dataset.flowSignature=signature;
      container.replaceChildren();
      for(const {id,title,nodes} of flows){
        const diagram=el('ol','','flex flex-wrap items-stretch gap-2 text-xs text-gray-200');
        diagram.setAttribute('role','list');
        diagram.setAttribute('aria-label',`${title}的字幕流程`);
        diagram.dataset.subtitleTaskFlow=id;
        for(const [index,node] of nodes.entries()){
          const item=el('li','','flex min-w-0 items-center gap-2');
          item.dataset.flowStage=node.id;
          item.dataset.flowStatus=node.status;
          if(index){
            const arrow=el('span','→','text-gray-400');
            arrow.setAttribute('aria-hidden','true');
            item.append(arrow);
          }
          const active=['queued','running','retry_wait','paused','cancelling'].includes(node.status);
          if(active)item.setAttribute('aria-current','step');
          const color=node.status==='failed'?'border-red-400':active?'border-sky-400':'border-[#535366]';
          const card=el('div','',`min-w-0 break-words rounded-lg border ${color} bg-[#1a1820] p-2`);
          card.append(el('p',node.title,'font-semibold text-white'),
            el('p',node.where,'text-gray-300'),
            el('p',[taskLabels[node.status],node.phase].filter(Boolean).join(' · '),'text-gray-200'));
          if(node.error)card.append(el('p',node.error,'text-rose-300'));
          if(node.status==='running'&&Number.isFinite(node.percent)&&node.percent>=0&&node.percent<=100){
            const bar=el('progress','','block w-full');
            bar.max=100;
            bar.value=node.percent;
            bar.setAttribute('aria-label',`${node.title}進度`);
            card.append(bar,el('span',`${node.percent}%`));
          }
          item.append(card);
          diagram.append(item);
        }
        const section=el('div','','space-y-2 rounded-lg border border-[#535366] p-3');
        section.append(el('p',title,'break-words text-sm font-medium text-white'),diagram);
        container.append(section);
      }
    }
    function renderCurrentJobs({focus=false}={}){
      const panel=byId('subtitle-current-job');
      if(!panel)return;
      const activeStatuses=['queued','running','retry_wait','cancelling','waiting_for_resume'];
      const current=currentJobs.map(job=>state.tasks.find(task=>task.task_id===job.task_id)||job);
      const list=[...current,...state.tasks.filter(task=>activeStatuses.includes(task.status)
        &&!current.some(job=>job.task_id===task.task_id))];
      if(!list.length&&state.tasks.length){
        list.push(state.tasks.reduce((latest,task)=>(task.created_at||0)>(latest.created_at||0)?task:latest));
      }
      panel.hidden=!submitNotice&&!list.length;
      const lines=list.map(task=>{
        const video=state.videos.find(item=>item.video_id===task.video_id);
        const name=video?.title||video?.name||task.video_id;
        const phase=libraryPhases[task.phase]||stageLabels[task.current_stage];
        const percent=task.stage_progress??task.progress;
        const progress=task.status==='running'&&Number.isFinite(percent)?`進度 ${percent}%`:'';
        const cues=Number.isFinite(task.processed_cues)?`已翻譯 ${task.processed_cues}／${task.total_cues} 句`:'';
        const time=Number.isFinite(task.processed_seconds)?`處理至 ${mediaTime(task.processed_seconds)}`:'';
        const publication=Object.values(task.publish_status||{}).find(value=>value.status==='failed');
        return [name,task.status==='queued'?'已收到，排隊中':label(statusLabels,task.status),phase,progress,cues,time,task.error,publication?.error].filter(Boolean).join(' · ');
      });
      const message=[submitNotice,...lines].filter(Boolean).join('\n');
      const statusNode=byId('subtitle-current-job-status');
      if(statusNode.textContent!==message)statusNode.textContent=message;
      statusNode.style.whiteSpace='pre-line';
      const bar=byId('subtitle-current-job-progress'),task=list[0];
      bar.hidden=list.length!==1||task.status!=='running';
      if(!bar.hidden){
        const value=task.stage_progress??task.progress;
        if(Number.isFinite(value))bar.value=value;
        else bar.removeAttribute('value');
      }
      renderTaskFlows(panel,list);
      if(focus&&!panel.hidden)panel.focus();
    }
    async function submitLibraryTranslation(trial){
      if(!libraryVideo)return;
      const video_id=libraryVideo.video_id;
      const key=`library:${video_id}`;
      if(busyActions.has(key))return;
      busyActions.add(key);
      currentJobs=[];submitNotice='正在提交字幕任務…';renderCurrentJobs({focus:true});
      libraryResult=null;
      byId('subtitle-library-error').textContent='';
      updateLibraryStatus();
      try{
        const item={video_id,library_translation:true};
        if(trial)item.trial_seconds=120;
        const result=await api('POST','/api/subtitles/tasks',{items:[item]});
        if(!result.items?.[0]?.success)throw new Error(result.items?.[0]?.error||'字幕任務沒有成功提交。');
        currentJobs=[result.items[0].task].filter(Boolean);submitNotice='';renderCurrentJobs({focus:true});
        status('字幕任務已加入佇列。');
        await refresh();
      }catch(error){
        submitNotice=error.message;renderCurrentJobs();
        if(libraryVideo?.video_id===video_id)byId('subtitle-library-error').textContent=error.message;
        status(error.message,true);
      }
      finally{busyActions.delete(key);updateLibraryStatus();}
    }
    function renderVideoErrors(){const box=byId('subtitle-video-errors');if(!box)return;box.replaceChildren();if(state.videoNotice)box.append(el('p',state.videoNotice));for(const error of state.videoErrors){box.append(el('p',`${label(sourceLabels,error.source,'影片來源')}：${error.error||'目前無法讀取'}`));}}
    function renderTasks(preserveFocus=false){
      const box=byId('subtitle-task-list');if(!box)return;
      if(byId('subtitle-redo-dialog')?.open||box.querySelector('details[open]')){pendingTaskRender=true;return;}
      if(!preserveFocus&&box.contains(root.activeElement)){pendingTaskRender=true;updateFocusedTaskFields();return;}
      const focusedTestId=preserveFocus&&box.contains(root.activeElement)?root.activeElement.dataset?.testid:null;
      pendingTaskRender=false;
      box.replaceChildren();
      if(!state.tasks.length){box.append(el('p','尚無字幕任務。選取影片後可提交新的字幕工作。','text-sm text-gray-400'));return;}
      for(const [index,task] of state.tasks.entries()){
        const row=el('article','', 'space-y-2 rounded-lg border border-[#3e3e4e] p-3');row.dataset.testid=`subtitle-task-${task.task_id}`;row.dataset.taskId=task.task_id;
        const source=state.videos.find(video=>video.video_id===task.video_id);
        const model=task.profile_snapshots?.[task.current_stage]?.profile;
        const title=el('h3',liveTaskTitle(task),'break-all text-sm font-semibold');title.dataset.taskLiveTitle='true';
        const progress=el('p',task.progress!=null?`進度 ${task.progress}%`:'排隊等待','text-xs text-gray-400');progress.dataset.taskLiveProgress='true';const errorLine=el('p',task.error?`錯誤：${task.error}`:'','break-words text-xs text-rose-300');errorLine.dataset.taskLiveError='true';errorLine.hidden=!task.error;row.append(title,progress,errorLine);
        const snapshots=Object.entries(task.profile_snapshots||{});
        if(snapshots.length){row.append(el('p',`已保存階段設定：${snapshots.map(([stage,snapshot])=>`${label(stageLabels,stage)} · ${snapshot.profile?.provider||'未知服務'} / ${snapshot.profile?.model||'未知模型'}`).join('；')}`,'break-words text-xs text-gray-400'));addSnapshotDetails(row,snapshots);}
        const actions=el('div','','flex flex-wrap gap-2');
        const publications=Object.entries(task.publish_status||{});
        if(publications.length)for(const [language,entry] of publications){const line=el('p',`輸出 ${label(languageLabels,language)}：${label(publicationLabels,entry.status)}${entry.error?` · ${entry.error}`:''}`,'break-words text-xs text-gray-400');line.dataset.taskPublicationLanguage=language;row.append(line);if(entry.status==='failed')addPublishRetry(task,language,actions);}
        const addAction=(action,label,handler)=>{const button=el('button',label,'min-h-10 rounded border border-[#3e3e4e] px-3 text-xs');button.type='button';button.dataset.testid=`subtitle-action-${action}-${task.task_id}`;button.addEventListener('click',async()=>{const key=`${task.task_id}:${action}`;if(busyActions.has(key))return;busyActions.add(key);button.disabled=true;try{await handler();}finally{busyActions.delete(key);if(button.isConnected)button.disabled=false;}});actions.append(button);};
        if(['waiting_for_resume','failed'].includes(task.status))addAction('resume','繼續',()=>act(task,'resume'));
        if(['queued','running','retry_wait','cancelling'].includes(task.status))addAction('cancel','取消',()=>act(task,'cancel'));
        if(['queued','waiting_for_resume'].includes(task.status)){
          addAction('up','往前',()=>act(task,'reorder',{position:Math.max(0,index-1)}));
          addAction('down','往後',()=>act(task,'reorder',{position:index+1}));
        }
        if(task.library_translation){
          if(source&&task.status==='completed')addAction('results','播放字幕結果',()=>openLibraryVideo(source,root.activeElement,task.task_id));
        }else{
          addAction('redo','重做階段',()=>openRedo(task));
          if(['queued','waiting_for_resume'].includes(task.status)&&!task.ever_started&&!task.inputs?.length)addAction('settings','套用新設定',()=>applySettings(task));
          addAction('results','查看字幕結果',()=>loadResults(task.video_id));
        }
        row.append(actions);box.append(row);
      }
      if(focusedTestId){const target=[...box.querySelectorAll('[data-testid]')].find(node=>node.dataset.testid===focusedTestId);target?.focus();}
    }
    async function act(task,action,extra={}){try{await api('POST',`/api/subtitles/tasks/${encodeURIComponent(task.task_id)}/action`,{action,...extra});await refresh();status('字幕任務已更新。');}catch(error){status(error.message,true);}}
    function addPublishRetry(task,language,actions){const button=el('button',`只重試 ${language} 儲存`,'min-h-10 rounded border border-[#3e3e4e] px-3 text-xs');button.type='button';button.dataset.testid=`subtitle-action-retry-publish-${task.task_id}-${language}`;button.addEventListener('click',()=>runOnce(`${task.task_id}:publish:${language}`,button,async()=>{try{await api('POST',`/api/subtitles/tasks/${encodeURIComponent(task.task_id)}/action`,{action:'retry_publish',language});await refresh();status(`已重試 ${language} 字幕儲存。`);}catch(error){status(error.message,true);}}));actions.append(button);}
    async function runOnce(key,button,handler){if(busyActions.has(key))return;busyActions.add(key);button.disabled=true;try{await handler();}finally{busyActions.delete(key);if(button.isConnected)button.disabled=false;}}
    let redoTask=null,redoResults=[],redoTriggerTestId=null,redoTrigger=null;
    async function openRedo(task){
      redoTrigger=root.activeElement;redoTriggerTestId=redoTrigger?.dataset?.testid||null;redoTask=task;const dialog=byId('subtitle-redo-dialog'),stage=byId('subtitle-redo-stage'),profile=byId('subtitle-redo-profile'),input=byId('subtitle-redo-input'),warning=byId('subtitle-redo-warning');const errorNode=byId('subtitle-redo-error');if(errorNode)errorNode.textContent='';
      stage.replaceChildren(...['vad','asr','correction','translation'].map(value=>{const option=el('option',label(stageLabels,value));option.value=value;return option;}));
      try{const data=await api('GET',`/api/subtitles/videos/${encodeURIComponent(task.video_id)}/results`);redoResults=data.results||[];}catch(error){redoResults=[];status(error.message,true);}
      let populatedStage=null;
      function updateRedoChoices(){
        const selected=stage.value;
        if(populatedStage!==selected){
          const previousProfile=profile.value;profile.replaceChildren();input.replaceChildren();const placeholder=el('option','請明確選擇上游版本');placeholder.value='';input.append(placeholder);
          const capability=selected==='vad'?'vad':selected==='asr'?'asr':selected;
          for(const item of settings.state.profiles.filter(candidate=>candidate.capabilities?.includes(capability))){const option=el('option',`${item.display_name} · ${item.model}`);option.value=item.profile_id;profile.append(option);}
          if([...profile.options].some(option=>option.value===previousProfile))profile.value=previousProfile;
          const upstream=selected==='asr'?redoResults.filter(item=>item.stage==='vad'):selected==='translation'?redoResults.filter(item=>['asr','correction'].includes(item.stage)):selected==='correction'?redoResults.filter(item=>item.stage==='asr'):[];
          const available=upstream.filter(item=>item.content_available);
          for(const result of available){const option=el('option',`${label(stageLabels,result.stage)} · ${label(languageLabels,result.language,'原文')} · ${readableDate(result.created_at)}${result.stale?' · 過期':''}`);option.value=result.result_id;option.dataset.stale=String(!!result.stale);input.append(option);}
          populatedStage=selected;
        }
        const upstream=selected==='asr'?redoResults.filter(item=>item.stage==='vad'):selected==='translation'?redoResults.filter(item=>['asr','correction'].includes(item.stage)):selected==='correction'?redoResults.filter(item=>item.stage==='asr'):[];
        const available=upstream.filter(item=>item.content_available);
        const needs=['asr','correction','translation'].includes(selected);input.disabled=!needs;
        warning.textContent=needs?(available.length?'請明確選擇有效且可讀取的上游版本；過期版本會標示。下游階段不會自動呼叫。':'找不到可讀取的上游字幕版本，請先完成前置階段。'):'此階段使用原始影片，不需要字幕上游版本。既有下游結果可能標為過期，不會自動重跑。';
        byId('subtitle-redo-language').disabled=selected!=='translation';
        const confirm=byId('subtitle-redo-confirm');if(confirm)confirm.disabled=!profile.value||(needs&&!input.value);
        const summary=byId('subtitle-redo-summary'),chosen=redoResults.find(item=>item.result_id===input.value),chosenProfile=settings.state.profiles.find(item=>item.profile_id===profile.value);
        if(summary)summary.textContent=`將只重做 ${label(stageLabels,selected)} (${chosenProfile?.provider||'服務'} / ${chosenProfile?.model||'模型'})${chosen?`，使用 ${label(stageLabels,chosen.stage)} 版本 ${chosen.result_id}${chosen.stale?'（已過期）':''}`:''}；既有下游版本可能標為過期，不會自動重跑。`;
      }
      stage.onchange=updateRedoChoices;profile.onchange=updateRedoChoices;input.onchange=updateRedoChoices;updateRedoChoices();dialog?.showModal();
    }
    async function redo(){
      if(!redoTask)return;const stage=byId('subtitle-redo-stage').value,profile_id=byId('subtitle-redo-profile').value,input_result_id=byId('subtitle-redo-input').value;
      if(!profile_id){status('請選擇此階段的設定檔。',true);return;}
      if(['asr','correction','translation'].includes(stage)&&!input_result_id){status('請明確選擇上游字幕版本。',true);return;}
      const key=`redo:${redoTask.task_id||redoTask.video_id}:${stage}`;if(busyActions.has(key))return;busyActions.add(key);status('');const button=byId('subtitle-redo-confirm'),wasFocused=root.activeElement===button;let failed=false;if(button)button.disabled=true;
      try{const body={action:'redo',stage,profile_id,input_result_id:input_result_id||null,allow_reasoning:!!byId('subtitle-allow-reasoning')?.checked,output_languages:[...root.querySelectorAll('input[name="subtitle-output-language"]:checked')].map(item=>item.value)};if(stage==='translation')body.language=byId('subtitle-redo-language').value.trim();if(redoTask.task_id)await api('POST',`/api/subtitles/tasks/${encodeURIComponent(redoTask.task_id)}/action`,body);else{delete body.action;await api('POST',`/api/subtitles/videos/${encodeURIComponent(redoTask.video_id)}/redo`,body);}byId('subtitle-redo-dialog')?.close();redoTask=null;await refresh();status('階段重做任務已加入佇列。');}catch(error){failed=true;status(error.message,true);}finally{busyActions.delete(key);if(button)button.disabled=false;if(failed)restoreFailedDialogActionFocus('subtitle-redo-dialog',button,wasFocused);}
    }
    async function applySettings(task){const profile_ids={};for(const stage of task.selected_stages||[]){const id=byId(`subtitle-stage-profile-${stage}`)?.value;if(id)profile_ids[stage]=id;}if((task.selected_stages||[]).some(stage=>!profile_ids[stage])){status('請為每個待套用階段選擇設定檔。',true);return;}await act(task,'apply_new_settings',{profile_ids});}
    async function loadResults(videoId){if(state.activeVideo!==videoId){state.preview=null;const preview=byId('subtitle-preview'),download=byId('subtitle-download');if(preview)preview.textContent='';if(download){download.hidden=true;if(download.dataset.objectUrl)URL.revokeObjectURL(download.dataset.objectUrl);delete download.dataset.objectUrl;}}state.activeVideo=videoId;const requestId=++resultsRequest;try{const data=await api('GET',`/api/subtitles/videos/${encodeURIComponent(videoId)}/results`);if(requestId!==resultsRequest||state.activeVideo!==videoId)return;state.results=data.results||[];renderResults();}catch(error){if(requestId===resultsRequest)status(error.message,true);}}
    function renderResults(){
      const box=byId('subtitle-results');if(!box)return;
      if(byId('subtitle-redo-dialog')?.open||box.contains(root.activeElement)||box.querySelector('details[open]')){pendingResultsRender=true;return;}
      pendingResultsRender=false;box.replaceChildren();
      if(!state.activeVideo||!state.results.length){box.append(el('p','尚無保存的字幕版本。','text-sm text-gray-400'));return;}
      const stagePosition=new Map();
      const resultVideoId=state.activeVideo;
      for(const result of state.results){const key=`${result.stage}:${result.language||''}`,position=stagePosition.get(key)||0;stagePosition.set(key,position+1);const row=el('article','', 'space-y-2 rounded-lg border border-[#3e3e4e] p-3');row.dataset.testid=`subtitle-result-${result.result_id}`;
        const source=state.videos.find(video=>video.video_id===resultVideoId);const sourceName=source?.title||source?.name||resultVideoId;
        row.append(el('h3',`${position===0?'最新版本 · ':position===1?'上一版本 · ':''}${sourceName} · ${label(stageLabels,result.stage)} · ${label(languageLabels,result.language)} · ${readableDate(result.created_at)}${result.stale?' · 上游版本已更新':''}${result.adopted?' · 已採用':''}${result.content_available?'':' · 內容已清理'}`,'break-words text-sm font-semibold'));
        const profile=result.profile_snapshot?.profile;row.append(el('p',`不可變模型快照：${profile?.display_name?`${profile.display_name} · `:''}${profile?.provider||'未知服務'} / ${profile?.model||'未知模型'}；上游版本：${result.input_result_ids?.join('、')||'影片來源'}`,'break-words text-xs text-gray-400'));addSnapshotDetails(row,[[result.stage,result.profile_snapshot]]);
        const actions=el('div','','flex flex-wrap gap-2');const button=(label,run)=>{const b=el('button',label,'min-h-10 rounded border border-[#3e3e4e] px-3 text-xs');b.type='button';b.addEventListener('click',()=>runOnce(`${resultVideoId}:${result.result_id}:${label}`,b,run));actions.append(b);};
        button('查看版本',async()=>{try{const data=await api('GET',`/api/subtitles/videos/${encodeURIComponent(resultVideoId)}/results/${encodeURIComponent(result.result_id)}`);if(state.activeVideo!==resultVideoId)return;const content=await api('GET',`/api/subtitles/videos/${encodeURIComponent(resultVideoId)}/results/${encodeURIComponent(result.result_id)}/content`);if(state.activeVideo!==resultVideoId)return;const current=typeof content.content==='string'?content.content:JSON.stringify(content.content,null,2);let display=current;if(['correction','translation'].includes(result.stage)&&data.inputs?.length){const parents=await Promise.all(data.inputs.map(parent=>api('GET',`/api/subtitles/videos/${encodeURIComponent(resultVideoId)}/results/${encodeURIComponent(parent.result_id)}/content`)));if(state.activeVideo!==resultVideoId)return;display=`上游版本\n${parents.map(parent=>typeof parent.content==='string'?parent.content:JSON.stringify(parent.content,null,2)).join('\n---\n')}\n\n目前版本\n${current}`;}state.preview=data;const preview=byId('subtitle-preview');if(preview)preview.textContent=display;const download=byId('subtitle-download');if(download.dataset.objectUrl)URL.revokeObjectURL(download.dataset.objectUrl);download.dataset.objectUrl=URL.createObjectURL(new Blob([current],{type:content.content_type}));download.href=download.dataset.objectUrl;download.download=content.filename;download.textContent=result.stage==='vad'?'下載 VAD 區間 JSON':'下載字幕 SRT';download.hidden=false;}catch(error){if(state.activeVideo===resultVideoId)status(error.message,true);}});
        if(result.stage!=='vad')button('發布字幕',async()=>{const defaultLanguage=result.language||(result.stage==='asr'||result.stage==='correction'?'ja':'zh-TW');const language=root.defaultView.prompt('輸出語言代碼（例如 zh-TW）',defaultLanguage);if(!language)return;const replace=root.defaultView.confirm('若存在同名字幕，是否明確替換？');try{const value=await api('POST',`/api/subtitles/videos/${encodeURIComponent(resultVideoId)}/results/${encodeURIComponent(result.result_id)}/action`,{action:'publish',output_language:language,replace_existing:replace});if(value.publish_status==='failed')status(`字幕發布失敗：${value.error||'儲存原因未提供'}`,true);else status(`字幕已發布${value.path?`：${value.path}`:''}。`);await refresh();}catch(error){status(error.message,true);}});
        if(position===1)button('恢復上一版本',async()=>{const output=result.stage==='vad'?'':root.defaultView.prompt('輸出語言代碼（留空只恢復字幕資料、不發布）',result.language||'');if(output===null)return;const replace=!!output&&root.defaultView.confirm('若同名字幕已存在，是否明確替換？');try{const value=await api('POST',`/api/subtitles/videos/${encodeURIComponent(resultVideoId)}/results/${encodeURIComponent(result.result_id)}/action`,{action:'restore',stage:result.stage,language:result.language,output_language:output||null,replace_existing:replace});const restored=value.restore_status==='restored';if(value.publish_status==='failed')status(`${restored?'結果已恢復；':''}字幕發布失敗：${value.error||'儲存原因未提供'}`,true);else if(value.publish_status==='published')status(`結果已恢復；字幕已發布${value.path?`：${value.path}`:''}。`);else status(restored?'結果已恢復；未要求發布字幕。':'上一個字幕版本已恢復。');await refresh();}catch(error){status(error.message,true);}});
        row.append(actions);box.append(row);
      }
    }
    function renderPublications(){
      const box=byId('subtitle-publications');if(!box||box.contains(root.activeElement))return;box.replaceChildren();
      if(!state.publications.length){box.append(el('p','尚無字幕發布紀錄。','text-sm text-gray-400'));return;}
      for(const publication of state.publications){
        const row=el('div','', 'flex flex-wrap items-center justify-between gap-2 rounded border border-[#3e3e4e] p-3');
        const source=state.videos.find(video=>video.video_id===publication.video_id);const title=source?.title||source?.name||publication.video_id;
        row.append(el('span',`${title} · ${label(languageLabels,publication.language)} · ${label(publicationLabels,publication.publish_status)}${publication.created_at?` · ${readableDate(publication.created_at)}`:''}${publication.error?` · ${publication.error}`:''}`,'break-words text-xs'));
        if(publication.publish_status==='failed'){
          const retry=el('button','只重試字幕儲存','min-h-10 rounded border border-[#3e3e4e] px-3 text-xs');retry.type='button';
          retry.dataset.testid=`subtitle-publication-retry-${publication.publication_id}`;retry.addEventListener('click',()=>runOnce(`publication:${publication.publication_id}`,retry,async()=>{try{const value=await api('POST',`/api/subtitles/videos/${encodeURIComponent(publication.video_id)}/results/${encodeURIComponent(publication.publication_id)}/action`,{action:'retry_publish'});await refresh();if(value.publish_status==='failed')status(`字幕儲存仍失敗：${value.error||'原因未提供'}`,true);else status('字幕儲存重試成功。');}catch(error){status(error.message,true);}}));row.append(retry);
        }
        box.append(row);
      }
    }
    async function submitSelected(){
      let spec;try{spec=requestBody();if(!spec)throw new Error('請至少選擇一個字幕階段。');}catch(error){status(error.message,true);return;}
      const videoIds=[...state.selected];if(!videoIds.length){status('請先選擇至少一部影片。',true);return;}
      const videoNames=videoIds.map(id=>{const video=state.videos.find(item=>item.video_id===id);return video?.title||video?.name||id;});
      const stageModels=spec.selected_stages.map(stage=>{const id=spec.profile_ids[stage]||spec.profile_ids.text;const profile=settings.state.profiles.find(item=>item.profile_id===id);return `${label(stageLabels,stage)}：${profile?.display_name||'設定檔'} (${profile?.provider||'服務未知'} / ${profile?.model||'模型未知'})`;});
      const summary=byId('subtitle-submit-summary');if(summary)summary.textContent=`影片：${videoNames.join('、')}。階段與模型：${stageModels.join('；')}。辨識來源語言：日文；翻譯目標語言：${spec.target_languages.join('、')||'未選擇'}；輸出字幕語言：${spec.output_languages.join('、')||'僅保存內部結果'}；額外思考${spec.allow_reasoning?'已明確允許':'停用或未知時由服務規則保護'}。各階段會使用目前設定檔快照。`;
      const errorNode=byId('subtitle-confirm-error');if(errorNode)errorNode.textContent='';byId('subtitle-confirm-dialog')?.showModal();
    }
    async function confirmSubmit(){
      if(submitting)return;
      let spec;try{spec=requestBody();if(!spec)throw new Error('請至少選擇一個字幕階段。');}catch(error){status(error.message,true);return;}
      const items=[...state.selected].map(video_id=>({video_id,...spec}));
      submitting=true;status('');
      const pending=byId('subtitle-confirm-pending');
      if(pending)pending.textContent='正在提交字幕任務…';
      const button=byId('subtitle-confirm-submit'),wasFocused=root.activeElement===button;let failed=false;if(button)button.disabled=true;
      try{
        const data=await api('POST','/api/subtitles/tasks',{items});
        const accepted=data.items||[];
        const rejected=accepted.filter(item=>!item.success);
        const acceptedTasks=accepted.filter(item=>item.success&&item.task).map(item=>item.task);
        if(!acceptedTasks.length)throw new Error(rejected.map(item=>item.error).join('；')||'沒有字幕任務成功送出。');
        state.selected=new Set(rejected.map(item=>item.video_id).filter(Boolean));
        currentJobs=acceptedTasks;
        submitNotice=rejected.length?`另有 ${rejected.length} 項未送出：${rejected.map(item=>item.error).join('；')}`:'';
        byId('subtitle-confirm-dialog')?.close();
        status(submitNotice,!!rejected.length);
        renderCurrentJobs({focus:true});
        await refresh();
      }
      catch(error){failed=true;status(error.message,true);}
      finally{submitting=false;if(pending)pending.textContent='';if(button)button.disabled=false;if(failed)restoreFailedDialogActionFocus('subtitle-confirm-dialog',button,wasFocused);}
    }
    function renderResultSelector(){
      const selector=byId('subtitle-result-video');
      if(!selector||selector.contains(root.activeElement))return;
      const previous=selector.value;
      const known=new Map(state.videos.map(video=>[video.video_id,video.title||video.name||video.video_id]));
      for(const task of state.tasks){
        if(!known.has(task.video_id))known.set(task.video_id,`${task.video_id} · 來源可能離線`);
      }
      selector.replaceChildren();
      for(const [id,title] of known){
        const option=el('option',title);
        option.value=id;
        selector.append(option);
      }
      if(known.has(previous))selector.value=previous;
      else if(selector.options.length)selector.value=selector.options[0].value;
    }
    function renderTaskPanels(){
      renderTasks();
      renderPublications();
      updateLibraryStatus();
      renderCurrentJobs();
    }
    async function refresh({scanVideos=false}={}){
      if(scanVideos&&!videoScanInFlight){
        videoScanInFlight=api('GET','/api/subtitles/videos').then(videos=>{
          if(indexSearch)return;
          state.videos=videos.videos||[];
          state.videoErrors=videos.errors||[];
          state.videoPartial=videos.partial===true;
          state.videoNotice=videos.notice||null;
          settings.state.localVad=videos.capabilities?.local_vad||settings.state.localVad;
          renderVideos();
          renderVideoErrors();
          renderTaskPanels();
          renderResultSelector();
        }).catch(error=>{
          state.videoNotice=`影片庫載入失敗：${error.message}`;
          renderVideoErrors();
        }).finally(()=>{videoScanInFlight=null;});
      }
      if(!refreshInFlight){
        refreshInFlight=api('GET','/api/subtitles/tasks').then(async tasks=>{
          state.tasks=tasks.tasks||[];
          state.publications=tasks.publications||[];
          renderTaskPanels();
          if(scanVideos)renderResultSelector();
          if(state.activeVideo)await loadResults(state.activeVideo);
        }).catch(error=>{status(error.message,true);}).finally(()=>{refreshInFlight=null;});
      }
      await Promise.all([refreshInFlight,scanVideos?videoScanInFlight:null]);
      return state;
    }
    function bind(){
      bindLibraryCaption();
      byId('subtitle-video-search')?.addEventListener('input',renderVideos);
      byId('subtitle-index-search')?.addEventListener('click',async()=>{
        const button=byId('subtitle-index-search'), notice=byId('subtitle-index-status'), requestId=++indexRequest;
        button.disabled=true;indexSearch=true;
        try{
          const data=await api('POST','/api/subtitles/videos/search',{query:byId('subtitle-video-search').value,subtitle_filter:byId('subtitle-video-filter').value});
          if(requestId!==indexRequest)return;
          indexSearch=true;state.videos=data.videos||[];state.videoErrors=data.errors||[];state.videoPartial=data.partial===true;
          state.videoNotice=data.partial?'索引候選超過 100 筆，請縮小搜尋範圍。':null;
          notice.textContent=`索引上次同步：${readableDate(data.sync_status?.last_success_at)||'尚未同步'}${data.sync_status?.state==='running'?'（同步中）':data.sync_status?.state==='failed'?'（最近同步失敗）':''}。找到 ${state.videos.length} 筆。`;
          renderVideos();renderVideoErrors();renderResultSelector();
        }catch(error){if(requestId===indexRequest)notice.textContent=error.message;}
        finally{button.disabled=false;}
      });
      byId('subtitle-index-clear')?.addEventListener('click',()=>{indexRequest++;indexSearch=false;byId('subtitle-video-search').value='';byId('subtitle-index-status').textContent='';refresh({scanVideos:true});});
      byId('subtitle-library-close')?.addEventListener('click',closeLibraryVideo);
      byId('subtitle-library-trial')?.addEventListener('click',()=>submitLibraryTranslation(true));
      byId('subtitle-library-full')?.addEventListener('click',()=>submitLibraryTranslation(false));
      const media=byId('subtitle-library-video');
      media?.addEventListener('loadedmetadata',updateLibraryStatus);
      media?.addEventListener('error',()=>{
        if(libraryVideo)byId('subtitle-library-error').textContent='無法播放這部影片，請檢查檔案是否仍在原位置，以及瀏覽器是否支援其格式。';
      });
      byId('subtitle-submit')?.addEventListener('click',submitSelected);
      byId('subtitle-confirm-submit')?.addEventListener('click',event=>{event.preventDefault();confirmSubmit();});
      byId('subtitle-confirm-cancel')?.addEventListener('click',()=>byId('subtitle-confirm-dialog')?.close());
      byId('subtitle-refresh')?.addEventListener('click',()=>refresh({scanVideos:true}));
      byId('subtitle-load-results')?.addEventListener('click',()=>{const id=byId('subtitle-result-video')?.value;if(id)loadResults(id);});
      byId('subtitle-redo-cancel')?.addEventListener('click',()=>byId('subtitle-redo-dialog')?.close());
      byId('subtitle-redo-confirm')?.addEventListener('click',event=>{event.preventDefault();redo();});
      const redoDialog=byId('subtitle-redo-dialog');redoDialog?.addEventListener('close',()=>{setTimeout(()=>{renderTasks(true);renderResults();if(redoTriggerTestId){const trigger=[...byId('subtitle-task-list')?.querySelectorAll('[data-testid]')||[]].find(node=>node.dataset.testid===redoTriggerTestId);trigger?.focus();}else if(redoTrigger?.isConnected)redoTrigger.focus();redoTrigger=null;redoTriggerTestId=null;},0);});
      for(const id of ['subtitle-task-list','subtitle-results'])byId(id)?.addEventListener('focusout',()=>{queueMicrotask(()=>{if(id==='subtitle-task-list'&&pendingTaskRender)renderTasks();if(id==='subtitle-results'&&pendingResultsRender)renderResults();});});
      root.defaultView?.setInterval(()=>{const panel=byId('tab-subtitles');if(!root.hidden&&panel&&!panel.classList.contains('hidden'))refresh();},3000);
      return {refresh,renderVideos,renderTasks,loadResults};
    }
    return {state,refresh,submitSelected,confirmSubmit,loadResults,bind};
  };
})();
