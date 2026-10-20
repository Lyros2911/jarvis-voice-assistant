// Jarvis V2 — Frontend (Whisper Edition)
const orb = document.getElementById('orb');
const status = document.getElementById('status');
const transcript = document.getElementById('transcript');

let ws;
let audioQueue = [];
let isPlaying = false;
let audioUnlocked = false;

// Recording state
let mediaRecorder = null;
let audioChunks = [];
let isRecording = false;

// Unlock audio on ANY user interaction
function unlockAudio() {
    if (!audioUnlocked) {
        const silent = new Audio('data:audio/mp3;base64,SUQzBAAAAAAAI1RTU0UAAAAPAAADTGF2ZjU4Ljc2LjEwMAAAAAAAAAAAAAAA//tQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAWGluZwAAAA8AAAACAAABhgC7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7//////////////////////////////////////////////////////////////////8AAAAATGF2YzU4LjEzAAAAAAAAAAAAAAAAJAAAAAAAAAAAAYZNIGPkAAAAAAAAAAAAAAAAAAAA//tQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAWGluZwAAAA8AAAACAAABhgC7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7//////////////////////////////////////////////////////////////////8AAAAATGF2YzU4LjEzAAAAAAAAAAAAAAAAJAAAAAAAAAAAAYZNIGPkAAAAAAAAAAAAAAAAAAAA');
        silent.play().then(() => {
            audioUnlocked = true;
        }).catch(() => {});
    }
}
document.addEventListener('click', unlockAudio, { once: false });
document.addEventListener('touchstart', unlockAudio, { once: false });
document.addEventListener('keydown', unlockAudio, { once: false });

function connect() {
    ws = new WebSocket(`ws://${location.host}/ws`);
    ws.onopen = () => {
        status.textContent = 'Verbunden — klicke den Orb zum Sprechen';
        setOrbState('thinking');
        ws.send(JSON.stringify({ type: 'text', text: 'Jarvis activate' }));
    };
    ws.onmessage = (event) => {
        const data = JSON.parse(event.data);
        if (data.type === 'confirm') {
            addConfirm(data.id, data.text);
            setOrbState('idle');
            status.textContent = 'Jarvis wartet auf Ihre Bestätigung';
        } else if (data.type === 'response') {
            // Streaming: Folgesaetze derselben Antwort an die letzte Jarvis-Zeile anhaengen
            const last = transcript.lastElementChild;
            if (data.cont && last && last.className === 'jarvis') {
                last.textContent += ` ${data.text}`;
                transcript.scrollTop = transcript.scrollHeight;
            } else {
                addTranscript(data.kind === 'error' ? 'error' : 'jarvis', data.text);
            }
        } else if (data.type === 'audio') {
            // Audio kommt nach dem Text derselben Zeile; leer = Sprachausgabe fehlgeschlagen
            if (data.audio && data.audio.length > 0) {
                queueAudio(data.audio);
            } else if (!isPlaying) {
                setOrbState('idle');
            }
        } else if (data.type === 'transcript') {
            expireConfirms();
            addTranscript('user', data.text);
            setOrbState('thinking');
            status.textContent = 'Jarvis denkt nach...';
        } else if (data.type === 'status') {
            status.textContent = data.text;
        }
    };
    ws.onclose = async () => {
        status.textContent = 'Verbindung verloren...';
        // Abgelaufene/fehlende Anmeldung: zur Login-Seite statt Endlos-Reconnect
        try {
            const r = await fetch('/static/style.css', { cache: 'no-store' });
            if (r.status === 401) { location.href = '/login'; return; }
        } catch (e) { /* Server nicht erreichbar — weiter versuchen */ }
        setTimeout(connect, 3000);
    };
}

function queueAudio(base64Audio) {
    audioQueue.push(base64Audio);
    if (!isPlaying) playNext();
}

function playNext() {
    if (audioQueue.length === 0) {
        isPlaying = false;
        setOrbState('idle');
        status.textContent = 'Klicke den Orb zum Sprechen';
        return;
    }
    isPlaying = true;
    setOrbState('speaking');
    status.textContent = '';

    const b64 = audioQueue.shift();
    const bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
    const blob = new Blob([bytes], { type: 'audio/mpeg' });
    const url = URL.createObjectURL(blob);
    const audio = new Audio(url);
    audio.onended = () => { URL.revokeObjectURL(url); playNext(); };
    audio.onerror = () => { URL.revokeObjectURL(url); playNext(); };
    audio.play().catch(err => {
        status.textContent = 'Klicke irgendwo damit Jarvis sprechen kann.';
        setOrbState('idle');
        document.addEventListener('click', function retry() {
            document.removeEventListener('click', retry);
            audio.play().then(() => {
                setOrbState('speaking');
                status.textContent = '';
            }).catch(() => playNext());
        });
    });
}

// Mic recording via MediaRecorder
async function startRecording() {
    // Browser geben das Mikrofon nur ueber HTTPS/localhost frei
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        status.textContent = 'Mikrofon ist hier nicht verfügbar. Bitte unten tippen.';
        return;
    }
    try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        mediaRecorder = new MediaRecorder(stream, { mimeType: 'audio/webm;codecs=opus' });
        audioChunks = [];

        mediaRecorder.ondataavailable = (e) => {
            if (e.data.size > 0) audioChunks.push(e.data);
        };

        mediaRecorder.onstop = async () => {
            stream.getTracks().forEach(t => t.stop());
            const blob = new Blob(audioChunks, { type: 'audio/webm' });
            if (blob.size < 1000) {
                status.textContent = 'Zu kurz — nochmal versuchen';
                setOrbState('idle');
                return;
            }
            setOrbState('thinking');
            status.textContent = 'Whisper transkribiert...';

            const reader = new FileReader();
            reader.onload = () => {
                const base64 = reader.result.split(',')[1];
                ws.send(JSON.stringify({ type: 'audio', audio: base64 }));
            };
            reader.readAsDataURL(blob);
        };

        mediaRecorder.start();
        isRecording = true;
        setOrbState('listening');
        status.textContent = '🔴 Aufnahme — sprechen Sie, dann klicken Sie erneut';
    } catch (err) {
        console.warn('Mikrofon-Fehler:', err);
        status.textContent = 'Mikrofon ist blockiert. Bitte Zugriff erlauben oder unten tippen.';
        setOrbState('idle');
    }
}

function stopRecording() {
    if (mediaRecorder && mediaRecorder.state === 'recording') {
        mediaRecorder.stop();
        isRecording = false;
    }
}

// Orb click = toggle recording
orb.addEventListener('click', () => {
    if (isPlaying) return;
    if (isRecording) {
        stopRecording();
    } else {
        startRecording();
    }
});

function setOrbState(state) { orb.className = state; }

function addTranscript(role, text) {
    const div = document.createElement('div');
    div.className = role;
    div.textContent = role === 'user' ? `Du: ${text}` : `Jarvis: ${text}`;
    transcript.appendChild(div);
    transcript.scrollTop = transcript.scrollHeight;
}

// Aktionsvorschlag: wird nur nach Klick auf "Ausführen" serverseitig ausgefuehrt
function addConfirm(id, text) {
    const card = document.createElement('div');
    card.className = 'confirm';
    const label = document.createElement('div');
    label.textContent = `Jarvis möchte: ${text}`;
    const buttons = document.createElement('div');
    buttons.className = 'confirm-buttons';
    const yes = document.createElement('button');
    yes.textContent = 'Ausführen';
    yes.className = 'yes';
    const no = document.createElement('button');
    no.textContent = 'Abbrechen';
    const decide = (approve) => {
        closeConfirm(card, approve ? 'Bestätigt — wird ausgeführt' : 'Abgebrochen');
        if (approve) { setOrbState('thinking'); status.textContent = 'Jarvis arbeitet...'; }
        ws.send(JSON.stringify({ type: 'confirm', id, approve }));
    };
    yes.addEventListener('click', () => decide(true));
    no.addEventListener('click', () => decide(false));
    buttons.append(yes, no);
    card.append(label, buttons);
    transcript.appendChild(card);
    transcript.scrollTop = transcript.scrollHeight;
}

function closeConfirm(card, note) {
    const buttons = card.querySelector('.confirm-buttons');
    if (!buttons) return;
    buttons.remove();
    const n = document.createElement('div');
    n.className = 'confirm-note';
    n.textContent = note;
    card.appendChild(n);
}

// Neue Nachricht = offene Vorschlaege verfallen (Server verwirft sie ebenfalls)
function expireConfirms() {
    document.querySelectorAll('.confirm').forEach(c => closeConfirm(c, 'Verfallen'));
}

// Text input fallback
const textInput = document.getElementById('text-input');
textInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && textInput.value.trim()) {
        const text = textInput.value.trim();
        textInput.value = '';
        expireConfirms();
        addTranscript('user', text);
        setOrbState('thinking');
        status.textContent = 'Jarvis denkt nach...';
        ws.send(JSON.stringify({ type: 'text', text }));
    }
});

connect();
