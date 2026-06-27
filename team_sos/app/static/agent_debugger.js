(function () {
  const IMAGE_URL = '/debug/agents/sos_multi_agent_architecture.png';
  const WALKER_URL = '/static/character_walk_nobg.gif';
  const IMAGE_SIZE = { width: 2300, height: 1350 };

  const HOTSPOTS = {
    supervisor: { label: 'Supervisor Agent', box: [1850, 150, 2160, 285] },
    safety: { label: 'Safety Agent', box: [95, 455, 285, 580] },
    respond: { label: 'Respond Agent', box: [355, 455, 545, 580] },
    intake: { label: 'Intake Agent', box: [650, 455, 840, 580] },
    triage: { label: 'Triage Agent', box: [910, 455, 1100, 580] },
    routing: { label: 'Routing Agent', box: [1170, 455, 1360, 580] },
    guide: { label: 'Guide Agent', box: [1430, 455, 1620, 580] },
    document: { label: 'Document Agent', box: [1690, 455, 1880, 580] },
    feedback: { label: 'Feedback Agent', box: [1950, 455, 2140, 580] },
    legal: { label: 'Legal Agent', box: [1010, 850, 1370, 1085] },
    retrieval: { label: 'RAG Search', box: [560, 895, 875, 1045] },
    casebook: { label: 'Casebook Search', box: [1540, 895, 1855, 1045] },
    schema: { label: 'Institution Schema', box: [100, 895, 450, 1045] },
    store: { label: 'Case Store / Logs', box: [1955, 895, 2265, 1045] },
  };

  const SYSTEM_POINTS = {
    user: { label: 'User', point: [185, 220] },
    frontend: { label: 'Frontend', point: [560, 220] },
    server: { label: 'FastAPI Server', point: [980, 220] },
    orchestrator: { label: 'Orchestrator', point: [1425, 220] },
    answer: { label: 'Final Answer', point: [185, 315] },
  };

  const STAGE_TO_AGENTS = {
    supervisor: ['supervisor'],
    safety: ['safety'],
    respond: ['respond'],
    intake: ['intake'],
    triage: ['triage'],
    routing: ['routing'],
    guide: ['guide'],
    document: ['document'],
    feedback: ['feedback'],
    verify: ['feedback'],
    legal: ['legal'],
    out_of_scope: ['triage', 'guide'],
    completed: [],
  };

  function agentsFromEvent(ev) {
    const stage = String(ev && ev.stage || '').toLowerCase();
    const message = String(ev && ev.message || '');
    const active = new Set(STAGE_TO_AGENTS[stage] || []);

    const checks = [
      ['Supervisor Agent', 'supervisor'],
      ['Safety Agent', 'safety'],
      ['Response Agent', 'respond'],
      ['Respond Agent', 'respond'],
      ['Intent Gate Agent', 'respond'],
      ['Intake Agent', 'intake'],
      ['Triage Agent', 'triage'],
      ['Routing Agent', 'routing'],
      ['Guide Agent', 'guide'],
      ['Document Agent', 'document'],
      ['Feedback Agent', 'feedback'],
      ['Legal Agent', 'legal'],
      ['Retrieval Agent', 'retrieval'],
      ['기관 스키마', 'schema'],
      ['유사 사례', 'casebook'],
      ['사례', 'casebook'],
      ['저장', 'store'],
    ];

    for (const [needle, key] of checks) {
      if (message.includes(needle)) active.add(key);
    }
    if (message.includes('법령') || message.includes('위반 가능성')) active.add('legal');
    return Array.from(active);
  }

  function stringifyValue(value) {
    if (value === undefined || value === null || value === '') return '없음';
    if (typeof value === 'string') return value;
    try {
      return JSON.stringify(value, null, 2);
    } catch (_err) {
      return String(value);
    }
  }

  function previewText(text, limit = 100) {
    const compact = String(text || '').replace(/\s+/g, ' ').trim();
    return compact.length > limit ? compact.slice(0, limit) + '…' : compact;
  }

  function createHotspot(key, spec) {
    const [x1, y1, x2, y2] = spec.box;
    const el = document.createElement('div');
    el.className = 'agent-debug-hotspot';
    el.dataset.agent = key;
    el.title = spec.label;
    el.style.left = `${(x1 / IMAGE_SIZE.width) * 100}%`;
    el.style.top = `${(y1 / IMAGE_SIZE.height) * 100}%`;
    el.style.width = `${((x2 - x1) / IMAGE_SIZE.width) * 100}%`;
    el.style.height = `${((y2 - y1) / IMAGE_SIZE.height) * 100}%`;
    return el;
  }

  function init() {
    if (window.AgentDebugger) return window.AgentDebugger;

    const toggle = document.createElement('button');
    toggle.className = 'agent-debug-toggle';
    toggle.type = 'button';
    toggle.title = 'Agent 디버거 열기';
    toggle.setAttribute('aria-label', 'Agent 디버거 열기');
    toggle.textContent = '◎';

    const panel = document.createElement('section');
    panel.className = 'agent-debug-panel';
    panel.setAttribute('aria-label', 'Agent debugger');
    panel.innerHTML = `
      <div class="agent-debug-head">
        <div class="agent-debug-title">Agent Debugger</div>
        <div class="agent-debug-current">대기 중</div>
        <button class="agent-debug-play" type="button" title="처음부터 경로 재생" aria-label="처음부터 경로 재생">▶</button>
        <button class="agent-debug-close" type="button" aria-label="닫기">×</button>
      </div>
      <div class="agent-debug-stage">현재 활성 Agent가 있으면 다이어그램에서 하이라이트됩니다.</div>
      <div class="agent-debug-canvas">
        <div class="agent-debug-diagram-wrap">
          <img class="agent-debug-diagram" src="${IMAGE_URL}" alt="SOS multi-agent architecture diagram" />
        </div>
      </div>
      <div class="agent-debug-log">
        <div class="agent-debug-log-head">
          <span>Call Trace</span>
          <span class="agent-debug-log-hint">hover: output · ←/→: route step</span>
        </div>
        <div class="agent-debug-log-body">
          <div class="agent-debug-empty">아직 호출된 Agent/Tool이 없습니다.</div>
        </div>
      </div>
    `;

    document.body.appendChild(panel);
    document.body.appendChild(toggle);

    const modal = document.createElement('div');
    modal.className = 'agent-debug-modal';
    modal.innerHTML = `
      <div class="agent-debug-modal-card" role="dialog" aria-modal="true" aria-label="Agent call detail">
        <div class="agent-debug-modal-head">
          <div class="agent-debug-modal-title">Agent Call Detail</div>
          <button class="agent-debug-modal-close" type="button" aria-label="닫기">×</button>
        </div>
        <div class="agent-debug-modal-body"></div>
      </div>
    `;
    document.body.appendChild(modal);

    const wrap = panel.querySelector('.agent-debug-diagram-wrap');
    const current = panel.querySelector('.agent-debug-current');
    const stageText = panel.querySelector('.agent-debug-stage');
    const logBody = panel.querySelector('.agent-debug-log-body');
    const modalTitle = modal.querySelector('.agent-debug-modal-title');
    const modalBody = modal.querySelector('.agent-debug-modal-body');
    const hotspotEls = {};
    Object.entries(HOTSPOTS).forEach(([key, spec]) => {
      const el = createHotspot(key, spec);
      hotspotEls[key] = el;
      wrap.appendChild(el);
    });

    const routeLayer = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    routeLayer.classList.add('agent-debug-route-layer');
    routeLayer.setAttribute('viewBox', `0 0 ${IMAGE_SIZE.width} ${IMAGE_SIZE.height}`);
    routeLayer.setAttribute('preserveAspectRatio', 'none');
    const routeLine = document.createElementNS('http://www.w3.org/2000/svg', 'polyline');
    routeLine.classList.add('agent-debug-route-line');
    routeLayer.appendChild(routeLine);
    wrap.appendChild(routeLayer);

    const runner = document.createElement('img');
    runner.className = 'agent-debug-runner';
    runner.src = WALKER_URL;
    runner.alt = '';
    runner.setAttribute('aria-hidden', 'true');
    wrap.appendChild(runner);

    let activeAgents = [];
    let lastMessage = '대기 중';
    let callSeq = 0;
    let routeTimer = null;
    let routeStartIndex = 0;
    let currentRouteKeys = [];
    let currentRouteIndex = 0;
    let routeMode = 'idle';
    let realtimeSeenLength = 0;
    let realtimeQueue = [];
    let realtimePlaying = false;
    const callLog = [];

    function centerOfBox(box) {
      return [(box[0] + box[2]) / 2, (box[1] + box[3]) / 2];
    }

    function pointForKey(key) {
      if (SYSTEM_POINTS[key]) return SYSTEM_POINTS[key].point;
      if (HOTSPOTS[key]) return centerOfBox(HOTSPOTS[key].box);
      return null;
    }

    function toCssPoint(point) {
      return {
        left: `${(point[0] / IMAGE_SIZE.width) * 100}%`,
        top: `${(point[1] / IMAGE_SIZE.height) * 100}%`,
      };
    }

    function compactRouteKeys(keys) {
      const compact = [];
      for (const key of keys) {
        if (!pointForKey(key)) continue;
        if (compact[compact.length - 1] !== key) compact.push(key);
      }
      return compact;
    }

    function labelForKey(key) {
      return HOTSPOTS[key]?.label || SYSTEM_POINTS[key]?.label || key;
    }

    function routeFromCallLog(includeReturnPath = false) {
      const called = callLog
        .slice(routeStartIndex)
        .filter((item) => item.kind === 'llm' || item.kind === 'tool')
        .map((item) => item.key);
      const core = compactRouteKeys(called);
      const base = compactRouteKeys(['user', 'frontend', 'server', 'orchestrator', ...core]);
      if (!includeReturnPath) return base;
      return compactRouteKeys([...base, 'orchestrator', 'server', 'frontend', 'answer']);
    }

    function setRunnerPosition(point, faceLeft) {
      const cssPoint = toCssPoint(point);
      runner.style.left = cssPoint.left;
      runner.style.top = cssPoint.top;
      runner.classList.toggle('face-left', !!faceLeft);
    }

    function stopRouteTimer() {
      if (routeTimer) {
        clearTimeout(routeTimer);
        routeTimer = null;
      }
    }

    function stopRealtimeQueue() {
      stopRouteTimer();
      realtimeQueue = [];
      realtimePlaying = false;
    }

    function drawRoute(routeKeys) {
      const points = routeKeys.map(pointForKey).filter(Boolean);
      routeLine.setAttribute('points', points.map((point) => point.join(',')).join(' '));
      routeLayer.classList.toggle('active', points.length >= 2);
      return points;
    }

    function moveToRouteIndex(index) {
      if (!currentRouteKeys.length) return;
      const clamped = Math.max(0, Math.min(index, currentRouteKeys.length - 1));
      const point = pointForKey(currentRouteKeys[clamped]);
      if (!point) return;
      const previousPoint = pointForKey(currentRouteKeys[currentRouteIndex]) || point;
      currentRouteIndex = clamped;
      runner.classList.add('active');
      setRunnerPosition(point, point[0] < previousPoint[0]);
      const key = currentRouteKeys[currentRouteIndex];
      activeAgents = HOTSPOTS[key] ? [key] : [];
      lastMessage = `답변 경로: ${labelForKey(key)}`;
      render();
    }

    function syncRealtimeRoute() {
      if (routeMode === 'manual') return;
      const nextRoute = routeFromCallLog(false);
      if (!nextRoute.length) return;
      routeMode = 'realtime';
      currentRouteKeys = nextRoute;
      drawRoute(currentRouteKeys);
      const newKeys = nextRoute.slice(realtimeSeenLength);
      realtimeSeenLength = Math.max(realtimeSeenLength, nextRoute.length);
      enqueueRealtimeKeys(newKeys);
    }

    function enqueueRealtimeKeys(keys) {
      const validKeys = (keys || []).filter((key) => pointForKey(key));
      if (!validKeys.length || routeMode === 'manual') return;
      realtimeQueue.push(...validKeys);
      if (!realtimePlaying) playRealtimeQueue();
    }

    function playRealtimeQueue() {
      if (routeMode !== 'realtime' || routeMode === 'manual') {
        realtimePlaying = false;
        return;
      }
      const key = realtimeQueue.shift();
      if (!key) {
        realtimePlaying = false;
        return;
      }
      realtimePlaying = true;
      const index = currentRouteKeys.indexOf(key);
      if (index >= 0) moveToRouteIndex(index);
      routeTimer = setTimeout(playRealtimeQueue, 560);
    }

    function playRouteOnceStep() {
      if (routeMode !== 'replay' || currentRouteKeys.length < 2) return;
      const nextIndex = currentRouteIndex + 1;
      if (nextIndex >= currentRouteKeys.length) {
        routeMode = 'held';
        moveToRouteIndex(currentRouteKeys.length - 1);
        lastMessage = `답변 경로 완료: ${labelForKey(currentRouteKeys[currentRouteIndex])}`;
        render();
        return;
      }
      moveToRouteIndex(nextIndex);
      routeTimer = setTimeout(playRouteOnceStep, 680);
    }

    function playAnswerRoute() {
      const routeKeys = routeFromCallLog(true);
      if (routeKeys.length < 2) return;
      stopRealtimeQueue();
      if (routeMode === 'manual') {
        currentRouteKeys = routeKeys;
        currentRouteIndex = Math.min(currentRouteIndex, currentRouteKeys.length - 1);
        drawRoute(currentRouteKeys);
        moveToRouteIndex(currentRouteIndex);
        lastMessage = `수동 경로 탐색: ${labelForKey(currentRouteKeys[currentRouteIndex])} (${currentRouteIndex + 1}/${currentRouteKeys.length})`;
        render();
        return;
      }
      routeMode = 'held';
      currentRouteKeys = routeKeys;
      drawRoute(currentRouteKeys);
      moveToRouteIndex(routeKeys.length - 1);
      lastMessage = `답변 경로 완료: ${labelForKey(currentRouteKeys[currentRouteIndex])}`;
      render();
    }

    function manualStep(delta) {
      if (!currentRouteKeys.length) {
        const routeKeys = routeFromCallLog(true);
        if (routeKeys.length < 2) return false;
        currentRouteKeys = routeKeys;
        drawRoute(currentRouteKeys);
      }
      stopRealtimeQueue();
      routeMode = 'manual';
      const length = currentRouteKeys.length;
      const nextIndex = ((currentRouteIndex + delta) % length + length) % length;
      moveToRouteIndex(nextIndex);
      lastMessage = `수동 경로 탐색: ${labelForKey(currentRouteKeys[currentRouteIndex])} (${currentRouteIndex + 1}/${currentRouteKeys.length})`;
      render();
      return true;
    }

    function replayRouteFromStart() {
      const routeKeys = routeFromCallLog(true);
      if (routeKeys.length < 2 && currentRouteKeys.length < 2) return false;
      stopRealtimeQueue();
      routeMode = 'replay';
      currentRouteKeys = routeKeys.length >= 2 ? routeKeys : currentRouteKeys;
      drawRoute(currentRouteKeys);
      currentRouteIndex = 0;
      moveToRouteIndex(0);
      lastMessage = '답변 경로를 처음부터 재생합니다.';
      render();
      routeTimer = setTimeout(playRouteOnceStep, 220);
      return true;
    }

    function isEditableTarget(target) {
      const tag = String(target && target.tagName || '').toLowerCase();
      return tag === 'input' || tag === 'textarea' || tag === 'select' || Boolean(target && target.isContentEditable);
    }

    function render() {
      const activeSet = new Set(activeAgents);
      Object.entries(hotspotEls).forEach(([key, el]) => {
        el.classList.toggle('active', activeSet.has(key));
        el.classList.toggle('primary', key === activeAgents[0]);
      });
      const labels = activeAgents.map((key) => HOTSPOTS[key]?.label || key);
      current.textContent = labels.length ? labels.join(', ') : '대기 중';
      stageText.textContent = lastMessage || '현재 활성 Agent가 있으면 다이어그램에서 하이라이트됩니다.';
    }

    function outputForEvent(ev, key) {
      const label = HOTSPOTS[key]?.label || key;
      const stage = String(ev && ev.stage || 'unknown');
      const message = String(ev && ev.message || '출력 정보가 아직 제공되지 않았습니다.');
      return [
        `${label}`,
        `stage: ${stage}`,
        '',
        message,
      ].join('\n');
    }

    function openDetail(record) {
      modalTitle.textContent = `${record.seq}. ${record.label} (${record.stage || 'status'})`;
      const inputText = stringifyValue(record.input);
      const outputText = stringifyValue(record.outputValue || record.output);
      modalBody.innerHTML = '';
      const inputBlock = document.createElement('section');
      inputBlock.className = 'agent-debug-io-block';
      const inputTitle = document.createElement('h4');
      inputTitle.textContent = 'Input';
      const inputPre = document.createElement('pre');
      inputPre.textContent = inputText;
      inputBlock.appendChild(inputTitle);
      inputBlock.appendChild(inputPre);

      const outputBlock = document.createElement('section');
      outputBlock.className = 'agent-debug-io-block';
      const outputTitle = document.createElement('h4');
      outputTitle.textContent = 'Output';
      const outputPre = document.createElement('pre');
      outputPre.textContent = outputText;
      outputBlock.appendChild(outputTitle);
      outputBlock.appendChild(outputPre);

      modalBody.appendChild(inputBlock);
      modalBody.appendChild(outputBlock);
      modal.classList.add('open');
    }

    function appendCall(key, ev) {
      if (!HOTSPOTS[key]) return;
      callSeq += 1;
      const record = {
        seq: callSeq,
        key,
        label: HOTSPOTS[key].label,
        stage: String(ev && ev.stage || ''),
        kind: ev && ev.type === 'agent_debug' ? (ev.kind || 'llm') : 'status',
        input: ev && ev.input !== undefined ? ev.input : { stage: ev && ev.stage, message: ev && ev.message },
        outputValue: ev && ev.output !== undefined ? ev.output : ev && ev.message,
        output: ev && ev.output !== undefined
          ? [
              `${HOTSPOTS[key].label}`,
              `stage: ${String(ev && ev.stage || 'unknown')}`,
              '',
              `Input:\n${stringifyValue(ev.input)}`,
              '',
              `Output:\n${stringifyValue(ev.output)}`,
            ].join('\n')
          : outputForEvent(ev, key),
        el: null,
        hasGeneratedOutput: false,
      };
      callLog.push(record);

      const empty = logBody.querySelector('.agent-debug-empty');
      if (empty) empty.remove();

      const item = document.createElement('div');
      item.className = `agent-debug-call ${record.kind}`;
      item.dataset.agent = key;
      item.dataset.output = record.output;
      item.dataset.preview = previewText(record.output);
      item.title = previewText(record.output);
      const kind = document.createElement('span');
      kind.className = 'agent-debug-call-kind';
      kind.textContent = record.kind === 'llm' ? 'LLM I/O' : record.kind === 'tool' ? 'TOOL I/O' : 'STATUS';
      const agentName = document.createElement('span');
      agentName.className = 'agent-debug-call-agent';
      agentName.textContent = `${record.seq}. ${record.label}`;
      const meta = document.createElement('span');
      meta.className = 'agent-debug-call-meta';
      meta.textContent = record.stage || 'status';
      item.appendChild(kind);
      item.appendChild(agentName);
      item.appendChild(meta);
      item.addEventListener('mouseenter', () => {
        activeAgents = [key];
        lastMessage = previewText(record.output);
        render();
      });
      item.addEventListener('mouseleave', () => {
        lastMessage = '호출 로그를 hover하면 해당 Agent/Tool의 출력값을 볼 수 있습니다.';
        render();
      });
      item.addEventListener('click', () => openDetail(record));
      record.el = item;
      logBody.appendChild(item);
      logBody.scrollTop = logBody.scrollHeight;
    }

    function appendCallsFromEvent(ev, keys) {
      (keys || agentsFromEvent(ev)).forEach((key) => appendCall(key, ev));
    }

    function updateLatestOutput(key, text, mode) {
      const value = String(text || '');
      if (!value) return;
      const record = [...callLog].reverse().find((item) => item.key === key);
      if (!record) return;
      const prefix = `${record.label}\nstage: ${record.stage || 'unknown'}\n\n`;
      const previousBody = record.output.startsWith(prefix) ? record.output.slice(prefix.length) : record.output;
      const body = mode === 'append' && record.hasGeneratedOutput ? previousBody + value : value;
      record.output = prefix + body;
      record.outputValue = body;
      record.hasGeneratedOutput = true;
      if (record.el) {
        record.el.dataset.output = record.output;
        record.el.dataset.preview = previewText(record.output);
        record.el.title = previewText(record.output);
      }
    }

    function appendDetailedCall(ev) {
      const key = String(ev && ev.agent || ev && ev.agent_key || ev && ev.stage || '').toLowerCase();
      appendCall(key, {
        type: 'agent_debug',
        kind: ev && ev.kind,
        stage: ev && ev.stage,
        message: `${HOTSPOTS[key]?.label || key} 입출력 기록`,
        input: ev && ev.input,
        output: ev && ev.output,
      });
      if (HOTSPOTS[key]) {
        activeAgents = [key];
        lastMessage = `${HOTSPOTS[key].label} 입출력 기록이 추가됐습니다.`;
        render();
        syncRealtimeRoute();
      }
    }

    const api = {
      open() {
        panel.classList.add('open');
        toggle.setAttribute('aria-expanded', 'true');
      },
      close() {
        panel.classList.remove('open');
        toggle.setAttribute('aria-expanded', 'false');
      },
      toggle() {
        panel.classList.toggle('open');
        toggle.setAttribute('aria-expanded', panel.classList.contains('open') ? 'true' : 'false');
      },
      setActive(keys, message) {
        activeAgents = (keys || []).filter((key) => HOTSPOTS[key]);
        lastMessage = message || (activeAgents.length ? 'Agent 실행 중' : '대기 중');
        render();
      },
      setActiveFromEvent(ev) {
        const keys = agentsFromEvent(ev);
        this.setActive(keys, ev && ev.message);
      },
      clear(message) {
        this.setActive([], message || '대기 중');
      },
      markTurnStart() {
        routeStartIndex = callLog.length;
        stopRealtimeQueue();
        routeMode = 'realtime';
        currentRouteKeys = compactRouteKeys(['user', 'frontend', 'server', 'orchestrator']);
        currentRouteIndex = 0;
        realtimeSeenLength = 1;
        drawRoute(currentRouteKeys);
        runner.classList.add('active');
        setRunnerPosition(pointForKey('user'), false);
        activeAgents = [];
        lastMessage = 'User 입력에서 Orchestrator까지 요청이 이동하고 있습니다.';
        render();
        enqueueRealtimeKeys(currentRouteKeys.slice(1));
      },
      playAnswerRoute,
      getActive() {
        return activeAgents.slice();
      },
      getCallLog() {
        return callLog.map(({ el, ...item }) => ({ ...item }));
      },
      clearCallLog() {
        callLog.length = 0;
        callSeq = 0;
        routeStartIndex = 0;
        currentRouteKeys = [];
        currentRouteIndex = 0;
        routeMode = 'idle';
        realtimeSeenLength = 0;
        stopRealtimeQueue();
        runner.classList.remove('active');
        routeLayer.classList.remove('active');
        logBody.innerHTML = '<div class="agent-debug-empty">아직 호출된 Agent/Tool이 없습니다.</div>';
      },
      appendOutput(key, text) {
        updateLatestOutput(key, text, 'append');
      },
      replaceOutput(key, text) {
        updateLatestOutput(key, text, 'replace');
      },
      recordAgentIO(ev) {
        appendDetailedCall(ev);
      },
      _agentsFromEvent: agentsFromEvent,
    };

    toggle.addEventListener('click', () => api.toggle());
    panel.querySelector('.agent-debug-play').addEventListener('click', () => replayRouteFromStart());
    panel.querySelector('.agent-debug-close').addEventListener('click', () => api.close());
    modal.querySelector('.agent-debug-modal-close').addEventListener('click', () => modal.classList.remove('open'));
    modal.addEventListener('click', (event) => {
      if (event.target === modal) modal.classList.remove('open');
    });
    document.addEventListener('keydown', (event) => {
      if (!panel.classList.contains('open') || isEditableTarget(event.target)) return;
      if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
      const moved = manualStep(event.key === 'ArrowRight' ? 1 : -1);
      if (moved) event.preventDefault();
    });
    window.AgentDebugger = api;
    render();
    return api;
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init, { once: true });
  } else {
    init();
  }
})();
