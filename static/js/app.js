(() => {
  const menuButton = document.querySelector('[data-menu-toggle]');
  const sidebarToggle = document.querySelector('[data-sidebar-collapse-toggle]');
  const overlay = document.querySelector('[data-menu-close]');

  const setMenuOpen = open => {
    document.body.classList.toggle('menu-open', open);
    if (menuButton) menuButton.setAttribute('aria-expanded', String(open));
    if (open) {
      document.body.classList.remove('sidebar-collapsed');
    }
  };

  if (overlay) overlay.addEventListener('click', () => setMenuOpen(false));
  document.querySelectorAll('.side-nav .nav-link').forEach(link => {
    link.addEventListener('click', () => {
      if (window.matchMedia('(max-width: 800px)').matches) setMenuOpen(false);
    });
  });

  if (menuButton) {
    menuButton.addEventListener('click', () => {
      setMenuOpen(menuButton.getAttribute('aria-expanded') !== 'true');
    });
  }

  if (sidebarToggle) {
    const setSidebarCollapsed = collapsed => {
      document.body.classList.toggle('sidebar-collapsed', collapsed);
      sidebarToggle.setAttribute('aria-label', collapsed ? 'Expand sidebar' : 'Collapse sidebar');
      sidebarToggle.setAttribute('aria-expanded', String(!collapsed));
      try {
        window.localStorage.setItem('sidebar-collapsed', String(collapsed));
      } catch (error) {
        console.warn('Could not save sidebar preference.', error);
      }
    };
    let savedCollapsed = false;
    try {
      savedCollapsed = window.localStorage.getItem('sidebar-collapsed') === 'true';
    } catch (error) {
      console.warn('Could not load sidebar preference.', error);
    }
    if (savedCollapsed && window.matchMedia('(min-width: 801px)').matches) {
      setSidebarCollapsed(true);
    }
    sidebarToggle.addEventListener('click', () => {
      setSidebarCollapsed(!document.body.classList.contains('sidebar-collapsed'));
    });
  }
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape') setMenuOpen(false);
  });

  document.querySelectorAll('form[data-confirm]').forEach(form => {
    form.addEventListener('submit', event => {
      if (!window.confirm(form.dataset.confirm)) event.preventDefault();
    });
  });

  document.querySelectorAll('[data-password-toggle]').forEach(toggle => {
    const input = toggle.closest('.password-field')?.querySelector('input');
    if (!input) return;

    const setVisible = visible => {
      input.type = visible ? 'text' : 'password';
      toggle.classList.toggle('is-visible', visible);
      toggle.setAttribute('aria-pressed', String(visible));
      toggle.setAttribute('aria-label', visible ? 'Hide password' : 'Show password');
    };

    toggle.addEventListener('click', () => {
      setVisible(input.type === 'password');
      input.focus({ preventScroll: true });
    });
  });

  const interview = document.querySelector('[data-mock-interview]');
  if (!interview) return;

  const setup = interview.querySelector('[data-interview-setup]');
  const startForm = interview.querySelector('[data-interview-start]');
  const session = interview.querySelector('[data-interview-session]');
  const cameraPreview = interview.querySelector('[data-camera-preview]');
  const screenPreview = interview.querySelector('[data-screen-preview]');
  const questionText = interview.querySelector('[data-interview-question]');
  const questionNumberLabel = interview.querySelector('[data-question-number]');
  const answerForm = interview.querySelector('[data-answer-form]');
  const answerButton = interview.querySelector('[data-answer-submit]');
  const recordStartButton = interview.querySelector('[data-record-start]');
  const recordStopButton = interview.querySelector('[data-record-stop]');
  const recordingPreview = interview.querySelector('[data-recording-preview]');
  const recordingStatus = interview.querySelector('[data-recording-status]');
  const sessionRating = interview.querySelector('[data-session-rating]');
  const sessionStatus = interview.querySelector('[data-session-status]');
  const setupStatus = interview.querySelector('[data-interview-status]');
  const feedbackList = interview.querySelector('[data-feedback-list]');
  const resultsDialog = interview.querySelector('[data-results-dialog]');
  const resultsStatus = interview.querySelector('[data-results-status]');
  const resultsTitle = interview.querySelector('[data-results-title]');
  const resultsRating = interview.querySelector('[data-results-rating]');
  const resultsList = interview.querySelector('[data-results-list]');
  const csrfToken = interview.querySelector('[name="csrfmiddlewaretoken"]').value;
  const topicSelect = interview.querySelector('[data-topic-select]');
  const otherTopic = interview.querySelector('[data-other-topic]');
  const focusField = interview.querySelector('[data-focus-field]');
  const focusSelect = interview.querySelector('[data-focus-select]');
  const topicAreas = JSON.parse(document.getElementById('mock-topic-areas')?.textContent || '{}');
  const codePanel = interview.querySelector('[data-code-panel]');
  const codeExamples = interview.querySelector('[data-code-examples]');
  const exampleInput = interview.querySelector('[data-example-input]');
  const exampleOutput = interview.querySelector('[data-example-output]');
  const voicePanel = interview.querySelector('[data-voice-panel]');
  const textPanel = interview.querySelector('[data-text-panel]');
  const textEditor = interview.querySelector('[data-text-editor]');
  const textSubmitButton = interview.querySelector('[data-text-submit]');
  const captureGrid = interview.querySelector('[data-capture-grid]');
  let liteMode = false;
  let modeReason = '';
  const modeNote = interview.querySelector('[data-mode-note]');
  const checkConnection = async () => {
    const conn = navigator.connection || {};
    const parts = [];
    let strong = true;
    if (conn.effectiveType) parts.push(conn.effectiveType);
    if (['slow-2g', '2g', '3g'].includes(conn.effectiveType)) strong = false;
    if (conn.saveData) { strong = false; parts.push('data saver on'); }
    if (conn.downlink) { parts.push(`${conn.downlink} Mbps`); if (conn.downlink < 1.5) strong = false; }
    if (conn.rtt) { parts.push(`${conn.rtt} ms latency`); if (conn.rtt > 500) strong = false; }
    let timer;
    let measured = false;
    let speed = null;
    try {
      const script = document.querySelector('script[src*="app.js"]');
      const probeUrl = `${script ? script.src.split('?')[0] : '/static/js/app.js'}?probe=${Date.now()}`;
      const started = performance.now();
      const controller = new AbortController();
      timer = setTimeout(() => controller.abort(), 8000);
      const response = await fetch(probeUrl, { cache: 'no-store', signal: controller.signal });
      if (!response.ok) throw new Error('Connection test failed');
      const bytes = (await response.arrayBuffer()).byteLength;
      const seconds = Math.max((performance.now() - started) / 1000, 0.05);
      const mbps = (bytes * 8) / seconds / 1e6;
      measured = true;
      speed = mbps.toFixed(1);
      parts.push(`measured ${mbps.toFixed(1)} Mbps`);
      if (mbps < 1.5) strong = false;
    } catch (error) {
      strong = false;
      parts.push('speed test failed');
    } finally {
      clearTimeout(timer);
    }
    return { strong, measured, speed, summary: parts.join(', ') };
  };
  const networkStatus = interview.querySelector('[data-network-status]');
  const showNetworkStatus = check => {
    if (!networkStatus) return;
    networkStatus.classList.toggle('is-ok', check.strong);
    networkStatus.classList.toggle('is-degraded', !check.strong);
    networkStatus.textContent = check.measured ? `${check.strong ? 'Good' : 'Slow'} · ${check.speed} Mbps` : 'Check failed';
    interview.querySelector('[data-network-detail]').textContent = check.strong
      ? `Connection looks suitable for video (${check.summary}); actual quality may vary.`
      : `Connection may interrupt video (${check.summary}). Practice mode or a full session will be offered.`;
  };
  let networkCheckStartedAt = 0;
  let networkCheckReady = false;
  let networkCheckPromise;
  const getNetworkCheck = (force = false) => {
    if (force || !networkCheckPromise || Date.now() - networkCheckStartedAt > 60_000) {
      networkCheckStartedAt = Date.now();
      networkCheckReady = false;
      networkStatus.textContent = 'Checking...';
      const current = checkConnection().then(check => {
        if (networkCheckPromise === current) {
          networkCheckReady = true;
          showNetworkStatus(check);
        }
        return check;
      });
      networkCheckPromise = current;
    }
    return networkCheckPromise;
  };
  getNetworkCheck();
  const codeLanguage = interview.querySelector('[data-code-language]');
  const codeEditor = interview.querySelector('[data-code-editor]');
  const codeRunButton = interview.querySelector('[data-code-run]');
  const codeSubmitButton = interview.querySelector('[data-code-submit]');
  const codeOutput = interview.querySelector('[data-code-output]');
  const codeNote = interview.querySelector('[data-code-note]');
  const maxQuestions = 10;
  let cameraStream;
  let screenStream;
  let recorder;
  let recordingChunks = [];
  let recordingBlob;
  let recordingUrl;
  let recordingTimer;
  let recordingSeconds = 0;
  let role = '';
  let focus = '';
  let customTopics = '';
  let difficulty = 'medium';
  let testType = 'interview';
  let questionStyle = 'scenario';
  let sessionId = null;
  window.__mockReport = type => window.__mockIntegrityReport && window.__mockIntegrityReport(type);
  window.__mockIntegrity = () => ({ sessionId, question: typeof questionNumber === 'number' ? questionNumber : null });
  let questions = [];
  let pendingFeedback = [];
  let failedQuestionNumbers = [];
  let submittedAnswers = 0;
  let ending = false;
  let questionNumber = 1;
  let currentQuestion = '';
  let currentQuestionData = null;
  let lastRunOutput = '';
  let pythonWorker = null;
  let sqlEngine = null;
  let history = [];
  let busy = false;

  const setStatus = (element, message, isError = false, isLoading = false) => {
    element.textContent = message;
    element.classList.toggle('is-error', isError);
    element.classList.toggle('is-loading', isLoading);
  };

  const stopCapture = () => {
    if (recorder?.state === 'recording') recorder.stop();
    if (recordingTimer) window.clearInterval(recordingTimer);
    [cameraStream, screenStream].forEach(stream => {
      if (stream) stream.getTracks().forEach(track => track.stop());
    });
    cameraStream = null;
    screenStream = null;
    cameraPreview.srcObject = null;
    screenPreview.srcObject = null;
  };

  const clearRecording = () => {
    if (recordingUrl) URL.revokeObjectURL(recordingUrl);
    recordingUrl = null;
    recordingBlob = null;
    recordingChunks = [];
    recordingPreview.removeAttribute('src');
    recordingPreview.hidden = true;
    recordStartButton.disabled = false;
    recordStopButton.disabled = true;
    answerButton.disabled = true;
    setStatus(recordingStatus, '');
  };

  const captureFrame = video => {
    if (!video.videoWidth || !video.videoHeight) throw new Error('Wait for both previews to become ready.');
    const scale = Math.min(1, 640 / video.videoWidth);
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(video.videoWidth * scale);
    canvas.height = Math.round(video.videoHeight * scale);
    canvas.getContext('2d').drawImage(video, 0, 0, canvas.width, canvas.height);
    return canvas.toDataURL('image/jpeg', 0.55);
  };

  const blobToDataUrl = blob => new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.addEventListener('load', () => resolve(reader.result));
    reader.addEventListener('error', () => reject(new Error('Could not read the recording.')));
    reader.readAsDataURL(blob);
  });

  const updateSessionRating = rating => {
    if (typeof rating !== 'number') return;
    sessionRating.textContent = `Saved rating ${rating.toFixed(1)}/5`;
    sessionRating.hidden = false;
  };

  const requestAI = async payload => {
    let response;
    try {
      response = await fetch(interview.dataset.aiUrl, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken },
        body: JSON.stringify({ ...payload, role, focus, custom_topics: customTopics, difficulty, consent: true, history, ...(payload.action === 'question' ? { lite: liteMode, mode_reason: modeReason, test_type: testType, question_style: questionStyle } : {}) }),
      });
    } catch (networkError) {
      const error = new Error('Network problem. Please check your connection.');
      error.retryable = true;
      throw error;
    }
    let result = {};
    try {
      result = await response.json();
    } catch (parseError) {
      result = {};
    }
    if (!response.ok) {
      const error = new Error(result.error || 'The AI request failed. Please try again.');
      error.status = response.status;
      error.retryable = response.status === 429 || response.status >= 500;
      throw error;
    }
    return result;
  };

  const appendFeedback = (feedback, number, target) => {
    const empty = target.querySelector('.mock-feedback-empty');
    if (empty) empty.remove();
    const item = document.createElement('article');
    item.className = 'mock-feedback-item';
    item.dataset.questionNumber = number;
    const heading = document.createElement('div');
    heading.className = 'mock-feedback-item-heading';
    const title = document.createElement('h3');
    title.textContent = `Question ${number}`;
    const score = document.createElement('span');
    score.className = 'mock-score';
    score.textContent = `${feedback.score}/5`;
    heading.append(title, score);
    item.append(heading);
    if (feedback.question) {
      const question = document.createElement('p');
      question.className = 'mock-feedback-question';
      question.textContent = feedback.question;
      item.append(question);
    }
    [
      ['Answer', feedback.answer_feedback],
      ['Camera', feedback.camera_feedback],
      ['Screen', feedback.screen_feedback],
    ].forEach(([label, text]) => {
      const section = document.createElement('section');
      const labelElement = document.createElement('strong');
      labelElement.textContent = label;
      if (!text) return;
      const content = document.createElement('p');
      content.textContent = text;
      section.append(labelElement, content);
      item.append(section);
    });
    target.append(item);
  };

  const finishSession = message => {
    stopCapture();
    clearRecording();
    interview.querySelector('[data-capture-grid]').hidden = true;
    answerForm.hidden = true;
    if (pythonWorker) {
      pythonWorker.terminate();
      pythonWorker = null;
    }
    interview.querySelector('[data-session-finished]').hidden = false;
    interview.querySelector('[data-question-state]').textContent = 'Complete';
    setStatus(sessionStatus, message);
  };

  const PYODIDE_URL = 'https://cdn.jsdelivr.net/pyodide/v0.26.4/full/pyodide.js';
  const SQLJS_BASE = 'https://cdnjs.cloudflare.com/ajax/libs/sql.js/1.10.3/';
  const WORKER_SOURCE = `
    importScripts('${PYODIDE_URL}');
    let py;
    self.onmessage = async event => {
      let out = '';
      try {
        if (!py) py = await loadPyodide();
        py.setStdout({ batched: line => { out += line + '\\n'; } });
        py.setStderr({ batched: line => { out += line + '\\n'; } });
        await py.runPythonAsync(event.data.code, { globals: py.globals.get('dict')() });
        self.postMessage({ output: out });
      } catch (error) {
        self.postMessage({ output: out + String(error.message || error), failed: true });
      }
    };
  `;

  const loadScript = src => new Promise((resolve, reject) => {
    const script = document.createElement('script');
    script.src = src;
    script.addEventListener('load', resolve);
    script.addEventListener('error', () => reject(new Error('Could not load the code runner. Check your connection.')));
    document.head.append(script);
  });

  const runPython = code => new Promise(resolve => {
    if (!pythonWorker) {
      pythonWorker = new Worker(URL.createObjectURL(new Blob([WORKER_SOURCE], { type: 'text/javascript' })));
    }
    const worker = pythonWorker;
    const timer = window.setTimeout(() => {
      worker.terminate();
      if (pythonWorker === worker) pythonWorker = null;
      resolve('Stopped: the code took longer than 30 seconds to run.');
    }, 30000);
    worker.onmessage = event => {
      window.clearTimeout(timer);
      resolve(event.data.output || '(no output)');
    };
    worker.onerror = () => {
      window.clearTimeout(timer);
      worker.terminate();
      if (pythonWorker === worker) pythonWorker = null;
      resolve('The Python runner failed to start. Check your connection and try again.');
    };
    worker.postMessage({ code });
  });

  const runSql = async code => {
    if (!sqlEngine) {
      await loadScript(`${SQLJS_BASE}sql-wasm.js`);
      sqlEngine = await window.initSqlJs({ locateFile: file => `${SQLJS_BASE}${file}` });
    }
    const db = new sqlEngine.Database();
    try {
      const results = db.exec(code);
      if (!results.length) return 'Statements ran successfully (no rows returned).';
      return results.map(table => [
        table.columns.join(' | '),
        ...table.values.map(row => row.map(value => (value === null ? 'NULL' : value)).join(' | ')),
      ].join('\n')).join('\n\n');
    } catch (error) {
      return `Error: ${error.message}`;
    } finally {
      db.close();
    }
  };

  const updateCodeNote = () => {
    const language = codeLanguage.value;
    codeRunButton.disabled = language === 'pyspark';
    codeNote.textContent = {
      python: 'Runs in your browser (first run takes a few seconds to load). Standard library only.',
      sql: 'Runs on a fresh in-browser SQLite database each time, so keep the CREATE TABLE and INSERT statements in your code.',
      pyspark: 'PySpark cannot run in the browser. Write your solution and submit it for review.',
    }[language];
  };

  const showQuestion = number => {
    const data = questions[number - 1];
    currentQuestionData = data;
    currentQuestion = data.text;
    questionNumberLabel.textContent = number;
    questionText.textContent = data.text;
    const isCoding = data.type === 'coding';
    codeExamples.hidden = !isCoding || !data.example_input || !data.example_output;
    exampleInput.textContent = isCoding ? (data.example_input || '') : '';
    exampleOutput.textContent = isCoding ? (data.example_output || '') : '';
    codePanel.hidden = !isCoding;
    voicePanel.hidden = isCoding || liteMode;
    textPanel.hidden = isCoding || !liteMode;
    if (liteMode && !isCoding) textEditor.value = '';
    if (isCoding) {
      codeLanguage.value = data.language || 'python';
      codeEditor.value = data.starter || '';
      codeOutput.textContent = 'Output will appear here.';
      lastRunOutput = '';
      updateCodeNote();
    }
  };

  codeLanguage.addEventListener('change', updateCodeNote);

  const blockEditorPaste = event => {
    event.preventDefault();
    setStatus(sessionStatus, 'Pasting is disabled in the code editor. Type your solution.', true);
  };
  codeEditor.addEventListener('paste', blockEditorPaste);
  codeEditor.addEventListener('drop', blockEditorPaste);
  codeEditor.addEventListener('keydown', event => {
    if (event.key !== 'Tab') return;
    event.preventDefault();
    const { selectionStart, selectionEnd, value } = codeEditor;
    codeEditor.value = `${value.slice(0, selectionStart)}    ${value.slice(selectionEnd)}`;
    codeEditor.selectionStart = codeEditor.selectionEnd = selectionStart + 4;
  });

  codeRunButton.addEventListener('click', async () => {
    const code = codeEditor.value;
    if (!code.trim()) {
      codeOutput.textContent = 'Write some code first.';
      return;
    }
    codeRunButton.disabled = true;
    codeOutput.textContent = 'Running...';
    try {
      lastRunOutput = codeLanguage.value === 'sql' ? await runSql(code) : await runPython(code);
    } catch (error) {
      lastRunOutput = error.message || 'The code could not be run.';
    }
    codeOutput.textContent = lastRunOutput;
    updateCodeNote();
  });

  const syncFocusOptions = () => {
    const areas = topicAreas[topicSelect.value] || [];
    focusSelect.replaceChildren(new Option('Overall (all topics)', ''), ...areas.map(area => new Option(area, area)));
    focusField.hidden = areas.length === 0;
  };
  const syncQuestionStyle = () => {
    interview.querySelector('[data-question-style-field]').hidden = startForm.elements.test_type.value !== 'interview';
    startForm.elements.question_style.required = startForm.elements.test_type.value === 'interview';
  };
  startForm.querySelectorAll('[name="test_type"]').forEach(input => input.addEventListener('change', syncQuestionStyle));
  syncQuestionStyle();

  topicSelect.addEventListener('change', () => {
    const isOther = topicSelect.value === '__other__';
    otherTopic.hidden = !isOther;
    otherTopic.required = isOther;
    syncFocusOptions();
  });
  syncFocusOptions();
  const setupSteps = [...startForm.querySelectorAll('[data-setup-step]')];
  const showSetupStep = number => {
    setupSteps.forEach(panel => { panel.hidden = Number(panel.dataset.setupStep) !== number; });
    startForm.querySelectorAll('[data-setup-indicator]').forEach(indicator => {
      if (Number(indicator.dataset.setupIndicator) === number) indicator.setAttribute('aria-current', 'step');
      else indicator.removeAttribute('aria-current');
    });
  };
  const validateStep = number => {
    const panel = setupSteps[number - 1];
    for (const field of panel.querySelectorAll('input, select')) {
      if (field.willValidate && !field.reportValidity()) return false;
    }
    if (number === 2 && topicSelect.value === '__other__' && !otherTopic.value.trim()) {
      otherTopic.setCustomValidity('Enter a topic.');
      otherTopic.reportValidity();
      otherTopic.setCustomValidity('');
      return false;
    }
    return true;
  };
  const updateReview = () => {
    const type = startForm.elements.test_type.value;
    const selected = select => select.options[select.selectedIndex].text;
    interview.querySelector('[data-review-type]').textContent = type === 'coding' ? 'Coding test' : 'Interview';
    interview.querySelector('[data-review-topic]').textContent = topicSelect.value === '__other__' ? otherTopic.value.trim() : selected(topicSelect);
    interview.querySelector('[data-review-style-row]').hidden = type === 'coding';
    interview.querySelector('[data-review-style]').textContent = type === 'interview' ? selected(startForm.elements.question_style) : '';
    interview.querySelector('[data-review-difficulty]').textContent = selected(startForm.elements.difficulty);
    interview.querySelector('[data-review-focus]').textContent = startForm.elements.custom_topics.value.trim() || (focusField.hidden ? 'Overall' : selected(focusSelect));
    startForm.querySelector('button[type="submit"]').textContent = type === 'coding' ? 'Start coding test →' : 'Start interview →';
  };
  startForm.querySelectorAll('[data-setup-next]').forEach((button, index) => {
    button.addEventListener('click', () => {
      const step = index + 1;
      if (!validateStep(step)) return;
      if (step === 2) updateReview();
      setStatus(setupStatus, '');
      showSetupStep(step + 1);
    });
  });
  startForm.querySelectorAll('[data-setup-back]').forEach((button, index) => {
    button.addEventListener('click', () => { setStatus(setupStatus, ''); showSetupStep(index + 1); });
  });

  const wait = milliseconds => new Promise(resolve => window.setTimeout(resolve, milliseconds));
  const waitUntilVisible = () => {
    if (!document.hidden) return Promise.resolve();
    return new Promise(resolve => {
      const onVisibilityChange = () => {
        if (!document.hidden) {
          document.removeEventListener('visibilitychange', onVisibilityChange);
          resolve();
        }
      };
      document.addEventListener('visibilitychange', onVisibilityChange);
    });
  };

  // Score at most two answers at a time and retry busy/overloaded responses, so
  // answers are not lost when many students are being scored together.
  const FEEDBACK_CONCURRENCY = 2;
  const FEEDBACK_RETRIES = 4;
  let feedbackActive = 0;
  const feedbackWaiting = [];
  const acquireFeedbackSlot = () => new Promise(resolve => {
    if (feedbackActive < FEEDBACK_CONCURRENCY) {
      feedbackActive += 1;
      resolve();
    } else {
      feedbackWaiting.push(resolve);
    }
  });
  const releaseFeedbackSlot = () => {
    const next = feedbackWaiting.shift();
    if (next) next();
    else feedbackActive -= 1;
  };
  const sendFeedback = async payload => {
    await acquireFeedbackSlot();
    try {
      for (let attempt = 0; ; attempt += 1) {
        try {
          return await requestAI(payload);
        } catch (error) {
          if (error.status === 409) return null;
          if (!error.retryable || attempt >= FEEDBACK_RETRIES) throw error;
          await wait(1500 * 2 ** attempt + Math.random() * 1000);
        }
      }
    } finally {
      releaseFeedbackSlot();
    }
  };

  const renderSessionResults = result => {
    resultsList.replaceChildren();
    feedbackList.replaceChildren();
    result.scores.forEach(score => {
      if (score.status === 'complete') {
        appendFeedback(score, score.question_number, resultsList);
        appendFeedback(score, score.question_number, feedbackList);
      } else if (score.status === 'failed') {
        const failed = document.createElement('p');
        failed.className = 'mock-feedback-empty is-error';
        failed.textContent = `Question ${score.question_number}: ${score.answer_feedback || 'Feedback could not be loaded.'}`;
        resultsList.append(failed);
      }
    });
    if (result.ready && result.session_rating !== null) {
      updateSessionRating(result.session_rating);
      resultsRating.textContent = `Overall rating ${result.session_rating.toFixed(1)}/5`;
      resultsRating.hidden = false;
    }
    if (result.pending_count) {
      resultsStatus.textContent = `${result.finished_answers} of ${result.expected_answers} answers reviewed. The rest are being reviewed and can take a few minutes.`;
    } else if (result.failed_answers) {
      resultsStatus.textContent = `${result.failed_answers} answer${result.failed_answers === 1 ? '' : 's'} could not be scored. The rating uses completed answers.`;
    } else {
      resultsStatus.textContent = `Results loaded for ${result.finished_answers} answers.`;
    }
  };

  const retryButton = interview.querySelector('[data-results-retry]');
  const pollResults = async (endedSessionId, failedNumbers, restartButton) => {
    const timeoutAt = Date.now() + 120000;
    while (Date.now() < timeoutAt) {
      await waitUntilVisible();
      const result = await requestAI({
        action: 'results',
        session_id: endedSessionId,
        failed_question_numbers: failedNumbers(),
      });
      renderSessionResults(result);
      retryButton.hidden = !(result.ready && result.retryable);
      retryButton.onclick = async () => {
        retryButton.hidden = true;
        resultsTitle.textContent = 'Your results are loading';
        try {
          await requestAI({ action: 'retry', session_id: endedSessionId });
          await pollResults(endedSessionId, () => [], restartButton);
        } catch (error) {
          resultsStatus.textContent = error.message || 'Could not retry. Please try again.';
        }
      };
      if (result.ready) {
        resultsTitle.textContent = 'Interview results';
        restartButton.disabled = false;
        return;
      }
      await wait(10000);
    }
    resultsTitle.textContent = 'Your answers are saved';
    resultsStatus.textContent = 'Feedback is still being prepared. You can close this window and open this page again in a few minutes to see it under Recent sessions.';
    restartButton.disabled = false;
  };

  const endSession = async (message, endReason = '') => {
    if (!sessionId || ending) return;
    ending = true;
    const endedSessionId = sessionId;
    const endedFeedbackRequests = [...pendingFeedback];
    const endedFailedNumbers = failedQuestionNumbers;
    const restartButton = interview.querySelector('[data-restart-session]');
    restartButton.disabled = true;
    finishSession(message);
    resultsTitle.textContent = 'Your results are loading';
    resultsStatus.textContent = 'Your answers are saved. Feedback is prepared in the background and appears here as it finishes.';
    resultsRating.hidden = true;
    resultsList.replaceChildren();
    resultsDialog.showModal();

    try {
      await requestAI({
        action: 'finish',
        session_id: endedSessionId,
        expected_answers: submittedAnswers,
        end_reason: endReason,
      });
      let feedbackRequestsSettled = false;
      Promise.all(endedFeedbackRequests).then(() => {
        feedbackRequestsSettled = true;
      });
      await pollResults(endedSessionId, () => (feedbackRequestsSettled ? endedFailedNumbers : []), restartButton);
    } catch (error) {
      resultsTitle.textContent = 'Results could not be loaded';
      resultsStatus.textContent = error.message || 'Please try again later.';
      restartButton.disabled = false;
    }
  };

  recordStartButton.addEventListener('click', () => {
    const audioTrack = cameraStream?.getAudioTracks()[0];
    if (!audioTrack || !window.MediaRecorder) {
      setStatus(recordingStatus, 'Audio recording is not supported by this browser.', true);
      return;
    }
    clearRecording();
    recordingChunks = [];
    const recordingStream = new MediaStream([audioTrack]);
    const mimeType = [
      'audio/webm;codecs=opus',
      'audio/mp4',
      'audio/webm',
      'audio/ogg;codecs=opus',
    ].find(type => MediaRecorder.isTypeSupported(type));
    const options = { audioBitsPerSecond: 32000 };
    if (mimeType) options.mimeType = mimeType;
    try {
      recorder = new MediaRecorder(recordingStream, options);
      recorder.addEventListener('dataavailable', event => {
        if (event.data.size) recordingChunks.push(event.data);
      });
      recorder.addEventListener('stop', () => {
        if (recordingTimer) window.clearInterval(recordingTimer);
        recordStopButton.disabled = true;
        recordStartButton.disabled = false;
        if (ending) {
          recordingChunks = [];
          return;
        }
        recordingBlob = new Blob(recordingChunks, { type: recorder.mimeType || 'audio/webm' });
        if (!recordingBlob.size) {
          setStatus(recordingStatus, 'No audio was captured. Try recording again.', true);
          return;
        }
        if (recordingBlob.size > 450000) {
          recordingBlob = null;
          setStatus(recordingStatus, 'That recording is too large. Try a shorter answer.', true);
          return;
        }
        recordingUrl = URL.createObjectURL(recordingBlob);
        recordingPreview.src = recordingUrl;
        recordingPreview.hidden = false;
        answerButton.disabled = false;
        setStatus(recordingStatus, 'Recording ready. Listen before sending.');
      });
      recorder.start(1000);
      recordingSeconds = 0;
      recordStartButton.disabled = true;
      recordStopButton.disabled = false;
      answerButton.disabled = true;
      setStatus(recordingStatus, 'Recording 00:00 / 01:00');
      recordingTimer = window.setInterval(() => {
        recordingSeconds += 1;
        if (recordingSeconds >= 60) {
          recorder.stop();
          return;
        }
        const minutes = String(Math.floor(recordingSeconds / 60)).padStart(2, '0');
        const seconds = String(recordingSeconds % 60).padStart(2, '0');
        setStatus(recordingStatus, `Recording ${minutes}:${seconds} / 01:00`);
      }, 1000);
    } catch (error) {
      recordStartButton.disabled = false;
      recordStopButton.disabled = true;
      setStatus(recordingStatus, error.message || 'Could not start audio recording.', true);
    }
  });

  recordStopButton.addEventListener('click', () => {
    if (recorder?.state === 'recording') recorder.stop();
  });

  const healthBox = interview.querySelector('[data-ai-health]');
  const healthRetry = interview.querySelector('[data-ai-health-retry]');
  const startButton = startForm.querySelector('button[type="submit"]');
  let healthStatus = 'checking';
  let healthRequest = 0;
  const updateStartButton = () => { startButton.disabled = busy || healthStatus === 'checking' || healthStatus === 'down'; };
  const checkHealth = async refresh => {
    if (!healthBox || !interview.dataset.healthUrl) return;
    const requestId = ++healthRequest;
    healthStatus = 'checking';
    healthBox.className = 'mock-readiness-value';
    healthBox.textContent = 'Checking...';
    interview.querySelector('[data-ai-detail]').textContent = 'Checking AI availability.';
    updateStartButton();
    let status = 'down';
    let message = 'Could not check AI status. Check your connection.';
    try {
      const response = await fetch(interview.dataset.healthUrl + (refresh ? '?refresh=1' : ''), {
        credentials: 'same-origin', headers: { 'Accept': 'application/json' },
      });
      const result = await response.json();
      status = response.ok ? result.status : 'down';
      message = result.message || message;
    } catch (error) {
      message = 'Could not check AI status. Check your connection and re-check.';
    }
    if (requestId !== healthRequest) return;
    healthStatus = ['ok', 'degraded'].includes(status) ? status : 'down';
    healthBox.className = `mock-readiness-value is-${healthStatus}`;
    healthBox.textContent = { ok: 'Working', degraded: 'Using backup', down: 'Unavailable' }[healthStatus];
    interview.querySelector('[data-ai-detail]').textContent = message;
    updateStartButton();
  };
  if (healthRetry) healthRetry.addEventListener('click', () => { checkHealth(true); getNetworkCheck(true); });
  checkHealth(false);
  startForm.addEventListener('submit', async event => {
    event.preventDefault();
    if (busy) return;
    if (healthStatus === 'checking' || healthStatus === 'down') {
      setStatus(setupStatus, 'AI is unavailable. Re-check the service before starting.', true);
      return;
    }
    if (!validateStep(1)) { showSetupStep(1); return; }
    if (!validateStep(2)) { showSetupStep(2); return; }
    busy = true;
    startForm.querySelector('button[type="submit"]').disabled = true;
    let pendingNetworkCheck = getNetworkCheck();
    if (!networkCheckReady) setStatus(setupStatus, 'Checking your connection...');
    let check = await pendingNetworkCheck;
    while (pendingNetworkCheck !== networkCheckPromise) {
      pendingNetworkCheck = networkCheckPromise;
      check = await pendingNetworkCheck;
    }
    liteMode = false;
    showNetworkStatus(check);
    if (!check.strong) {
      liteMode = window.confirm(
        'Your internet connection looks slow, which can interrupt a video interview.\n\n' +
        'Press OK to continue in Practice mode: you will answer by typing or coding, and your camera and screen sharing will stay off.\n\n' +
        'Press Cancel to continue with the full interview, which needs your camera, microphone and screen share.'
      );
    }
    modeReason = liteMode ? `practice mode; ${check.summary}` : check.summary;
    if (modeNote) {
      modeNote.hidden = !liteMode;
      modeNote.textContent = liteMode ? `Practice mode is on${check.strong ? '' : ` because your connection looks slow (${check.summary})`}. You will answer by typing or coding, with your camera and screen sharing off.` : '';
    }
    if (!liteMode && (!navigator.mediaDevices?.getUserMedia || !navigator.mediaDevices?.getDisplayMedia || !window.MediaRecorder)) {
      setStatus(setupStatus, 'This browser does not support camera, screen sharing, and audio recording.', true);
      busy = false;
      updateStartButton();
      return;
    }
    role = (topicSelect.value === '__other__' ? otherTopic.value : topicSelect.value).trim();
    focus = focusField.hidden ? '' : focusSelect.value;
    customTopics = startForm.elements.custom_topics ? startForm.elements.custom_topics.value : '';
    difficulty = startForm.elements.difficulty ? startForm.elements.difficulty.value : 'medium';
    testType = startForm.elements.test_type.value;
    questionStyle = testType === 'interview' ? startForm.elements.question_style.value : '';
    if (!role || !startForm.elements.consent.checked || healthStatus === 'down' || healthStatus === 'checking') {
      setStatus(setupStatus, 'Please check your selections and AI availability before starting.', true);
      busy = false;
      updateStartButton();
      return;
    }
    startForm.querySelector('button[type="submit"]').disabled = true;
    setStatus(setupStatus, liteMode ? 'Starting practice mode...' : 'Requesting camera, microphone, and screen access...');
    try {
      captureGrid.hidden = liteMode;
      if (!liteMode) {
        cameraStream = await navigator.mediaDevices.getUserMedia({ video: true, audio: true });
        cameraPreview.srcObject = cameraStream;
        await cameraPreview.play();
        screenStream = await navigator.mediaDevices.getDisplayMedia({
          video: { frameRate: 5, displaySurface: 'monitor' },
          audio: false,
          monitorTypeSurfaces: 'include',
          selfBrowserSurface: 'exclude',
          surfaceSwitching: 'exclude',
        });
        const surface = (screenStream.getVideoTracks()[0].getSettings() || {}).displaySurface;
        if (surface && surface !== 'monitor') {
          throw new Error('Please share your ENTIRE screen (not a window or a browser tab). Click Start again and choose "Entire screen".');
        }
        screenPreview.srcObject = screenStream;
        await screenPreview.play();
      }
      if (healthStatus === 'checking' || healthStatus === 'down') {
        throw new Error('AI availability changed. Re-check the service before starting.');
      }
      setup.hidden = true;
      session.hidden = false;
      questionNumber = 1;
      sessionId = null;
      history = [];
      sessionRating.hidden = true;
      feedbackList.replaceChildren(Object.assign(document.createElement('p'), {
        className: 'mock-feedback-empty',
        textContent: 'Feedback for each answer will appear here.',
      }));
      setStatus(sessionStatus, `Preparing your 10 ${role} questions. This may take a little while...`, false, true);
      const result = await requestAI({ action: 'question' });
      questions = result.questions;
      sessionId = result.session_id;
      showQuestion(1);
      pendingFeedback = [];
      failedQuestionNumbers = [];
      submittedAnswers = 0;
      ending = false;
      setStatus(sessionStatus, liteMode ? 'Practice mode is on. Ten questions are ready.' : 'Camera and screen are live. Ten questions are ready.');
      if (!liteMode) screenStream.getVideoTracks()[0].addEventListener('ended', () => { setStatus(sessionStatus, 'Screen sharing stopped. Please share your entire screen again by restarting if needed. Your trainer will see this.'); if (window.__mockReport) window.__mockReport('screen_share_stopped'); });
    } catch (error) {
      stopCapture();
      session.hidden = true;
      setup.hidden = false;
      setStatus(setupStatus, error.message || 'Camera and screen access are required to start.', true);
    } finally {
      busy = false;
      updateStartButton();
    }
  });

  answerForm.addEventListener('submit', async event => {
    event.preventDefault();
    const isCoding = currentQuestionData?.type === 'coding';
    const isText = liteMode && !isCoding;
    if (busy || ending || !currentQuestion || !sessionId || (!isCoding && !isText && !recordingBlob)) return;
    if (isText && !textEditor.value.trim()) {
      setStatus(sessionStatus, 'Type your answer before sending.', true);
      return;
    }
    if (isCoding && !codeEditor.value.trim()) {
      setStatus(sessionStatus, 'Write your code before submitting.', true);
      return;
    }
    busy = true;
    answerButton.disabled = true;
    codeSubmitButton.disabled = true;
    textSubmitButton.disabled = true;
    try {
      const answerPayload = isCoding
        ? { code: codeEditor.value, language: codeLanguage.value, code_output: lastRunOutput }
        : isText ? { text: textEditor.value }
        : { audio: await blobToDataUrl(recordingBlob) };
      const questionBeingAnswered = questionNumber;
      const questionFailureList = failedQuestionNumbers;
      const feedbackRequest = sendFeedback({
        action: 'feedback',
        session_id: sessionId,
        question_number: questionBeingAnswered,
        question: currentQuestion,
        ...answerPayload,
        ...(liteMode ? { lite: true } : { frames: { camera: captureFrame(cameraPreview), screen: captureFrame(screenPreview) } }),
      }).then(() => null).catch(error => {
        questionFailureList.push(questionBeingAnswered);
        return error;
      });
      pendingFeedback.push(feedbackRequest);
      submittedAnswers += 1;
      clearRecording();
      if (questionBeingAnswered >= maxQuestions) {
        await endSession('All ten answers are submitted. Results are loading.');
      } else {
        questionNumber += 1;
        showQuestion(questionNumber);
        setStatus(sessionStatus, 'Answer sent. Continue when you are ready; feedback will load at the end.');
      }
    } catch (error) {
      setStatus(sessionStatus, error.message || 'Could not get feedback. Please try again.', true);
      answerButton.disabled = !recordingBlob;
    } finally {
      codeSubmitButton.disabled = false;
      textSubmitButton.disabled = false;
      busy = false;
    }
  });

  interview.querySelector('[data-end-session]').addEventListener('click', () => {
    if (busy) return;
    if (submittedAnswers >= maxQuestions) {
      endSession('Session ended. Your results are loading.');
      return;
    }
    endProgress.textContent = `You have answered ${submittedAnswers} of ${maxQuestions} questions. Please finish all ${maxQuestions}; if you must stop, tell us why.`;
    endError.textContent = '';
    endDialog.showModal();
  });

  const endDialog = interview.querySelector('[data-end-dialog]');
  const endForm = interview.querySelector('[data-end-form]');
  const endProgress = interview.querySelector('[data-end-progress]');
  const endError = interview.querySelector('[data-end-error]');
  const endSelect = interview.querySelector('[data-end-reason-select]');
  const endText = interview.querySelector('[data-end-reason-text]');
  interview.querySelector('[data-end-cancel]').addEventListener('click', () => endDialog.close());
  endForm.addEventListener('submit', event => {
    event.preventDefault();
    const details = endText.value.trim();
    if (!endSelect.value || details.length < 5) {
      endError.textContent = 'Choose a reason and add a few words of detail.';
      return;
    }
    endDialog.close();
    endSession('Session ended. Your results are loading.', `${endSelect.value}: ${details}`);
  });

  window.addEventListener('beforeunload', event => {
    if (sessionId && !ending && submittedAnswers < maxQuestions) {
      event.preventDefault();
      event.returnValue = '';
    }
  });

  // Heartbeat that lets the server score queued answers while students are on the page.
  let draining = false;
  window.setInterval(() => {
    if (document.hidden || draining || !(sessionId || resultsDialog.open)) return;
    draining = true;
    requestAI({ action: 'drain' })
      .catch(() => {})
      .finally(() => { draining = false; });
  }, 30000);

  interview.querySelector('[data-results-close]').addEventListener('click', () => {
    resultsDialog.close();
  });

  interview.querySelector('[data-restart-session]').addEventListener('click', () => {
    stopCapture();
    clearRecording();
    history = [];
    sessionId = null;
    questions = [];
    pendingFeedback = [];
    failedQuestionNumbers = [];
    submittedAnswers = 0;
    questionNumber = 1;
    currentQuestion = '';
    currentQuestionData = null;
    ending = false;
    sessionRating.hidden = true;
    answerForm.hidden = false;
    interview.querySelector('[data-session-finished]').hidden = true;
    interview.querySelector('[data-capture-grid]').hidden = false;
    session.hidden = true;
    setup.hidden = false;
    showSetupStep(1);
    updateStartButton();
    setStatus(setupStatus, '');
  });

  // Finish scoring earlier sessions whose feedback is still queued.
  const queuedRows = [...document.querySelectorAll('[data-pending-session]')];
  const drainQueued = async () => {
    const stopAt = Date.now() + 5 * 60000;
    for (const row of queuedRows) {
      while (Date.now() < stopAt) {
        let result;
        try {
          await waitUntilVisible();
          result = await requestAI({ action: 'results', session_id: Number(row.dataset.pendingSession) });
        } catch (error) {
          return;
        }
        if (result.ready) {
          row.textContent = result.session_rating === null ? 'No score yet' : `${result.session_rating.toFixed(1)}/5`;
          row.className = 'mock-score';
          break;
        }
        await wait(15000);
      }
    }
  };
  if (queuedRows.length) drainQueued();
})();

(function () {
  var url = window.SIGNUP_POLL_URL;
  if (!url) return;
  var baseTitle = document.title.replace(/^\(\d+\)\s*/, '');
  var badge = document.querySelector('[data-signup-badge]');
  var last = null, polling = false;
  function render(count) {
    document.title = (count > 0 ? '(' + count + ') ' : '') + baseTitle;
    if (badge) { badge.textContent = count; badge.hidden = count <= 0; }
  }
  function poll() {
    if (document.hidden || polling) return;
    polling = true;
    fetch(url, { credentials: 'same-origin', headers: { 'Accept': 'application/json' } })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        if (!d) return;
        if (last !== null && d.count > last && 'Notification' in window && Notification.permission === 'granted') {
          new Notification('New sign-up request', { body: d.count + ' request(s) awaiting approval' });
        }
        last = d.count;
        render(d.count);
      })
      .catch(function () {})
      .finally(function () { polling = false; });
  }
  if ('Notification' in window && Notification.permission === 'default') Notification.requestPermission();
  document.addEventListener('visibilitychange', function () {
    if (!document.hidden) poll();
  });
  poll();
  setInterval(poll, 60000);
})();

(function () {
  const interview = document.querySelector('[data-mock-interview]');
  if (!interview) return;
  const url = interview.dataset.aiUrl;
  const csrf = (document.querySelector('[name=csrfmiddlewaretoken]') || {}).value
    || (document.cookie.match(/csrftoken=([^;]+)/) || [])[1] || '';
  const warning = interview.querySelector('[data-integrity-warning]');
  const getState = () => window.__mockIntegrity && window.__mockIntegrity();
  let leftAt = null;
  let count = 0;

  const report = (type, detail) => {
    const state = getState();
    if (!state || !state.sessionId) return;
    count += 1;
    fetch(url, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf },
      body: JSON.stringify({
        action: 'integrity', consent: true, session_id: state.sessionId,
        events: [{ type, detail: detail || '', question: state.question }],
      }),
    }).catch(() => {});
  };
  window.__mockIntegrityReport = report;

  const LIMIT = 7;
  const banner = document.createElement('div');
  banner.setAttribute('role', 'alert');
  banner.style.cssText = 'position:fixed;top:0;left:0;right:0;z-index:9999;background:#b42318;color:#fff;padding:14px 18px;font-weight:700;text-align:center;display:none';
  document.body.appendChild(banner);
  let tabSwitches = 0;
  window.__mockIntegrityWarn = () => {
    banner.textContent = tabSwitches >= LIMIT
      ? `Warning ${tabSwitches}: you keep leaving the interview tab. Every switch is recorded and your trainer will review it.`
      : `Warning ${tabSwitches} of ${LIMIT}: do not switch tabs or apps during the interview. Every switch is recorded.`;
    banner.style.display = 'block';
    setTimeout(() => { banner.style.display = 'none'; }, 8000);
  };
  document.addEventListener('visibilitychange', () => {
    const state = getState();
    if (!state || !state.sessionId) return;
    if (document.hidden) {
      tabSwitches += 1;
      report('tab_hidden');
    } else if (tabSwitches) {
      window.__mockIntegrityWarn();
    }
  });
  const block = event => {
    const state = getState();
    if (!state || !state.sessionId) return;
    event.preventDefault();
    banner.textContent = 'Copy, cut and paste are not allowed during the interview. Type your own answer.';
    banner.style.display = 'block';
    setTimeout(() => { banner.style.display = 'none'; }, 4000);
  };
  ['copy', 'cut', 'paste', 'drop'].forEach(name => document.addEventListener(name, block));
})();

(function () {
  const dialog = document.querySelector('[data-announcements]');
  if (!dialog || typeof dialog.showModal !== 'function') return;
  const slides = [...dialog.querySelectorAll('[data-announce-slide]')];
  const dots = [...dialog.querySelectorAll('[data-announce-dot]')];
  const shown = [...dialog.querySelectorAll('[data-announce-slide]')];
  dots.slice(shown.length).forEach(dot => dot.remove());
  let index = 0;
  let timer = null;
  const show = next => {
    index = (next + shown.length) % shown.length;
    shown.forEach((slide, i) => { slide.hidden = i !== index; });
    dots.slice(0, shown.length).forEach((dot, i) => dot.classList.toggle('is-on', i === index));
  };
  const restart = () => {
    clearInterval(timer);
    if (shown.length > 1) timer = setInterval(() => { if (index < shown.length - 1) show(index + 1); else clearInterval(timer); }, 15000);
  };
  dialog.addEventListener('mouseenter', () => clearInterval(timer));
  dialog.addEventListener('mouseleave', restart);
  dialog.querySelector('[data-announce-next]').addEventListener('click', () => { show(index + 1); restart(); });
  dialog.querySelector('[data-announce-prev]').addEventListener('click', () => { show(index - 1); restart(); });
  dots.forEach((dot, i) => dot.addEventListener('click', () => { show(i); clearInterval(timer); }));
  if (shown.length < 2) dialog.querySelector('.announce-nav').hidden = true;
  const close = () => {
    clearInterval(timer);
    dialog.close();
  };
  dialog.querySelector('[data-announce-close]').addEventListener('click', close);
  dialog.addEventListener('cancel', event => { event.preventDefault(); close(); });
  show(0);
  restart();
  dialog.showModal();
})();
