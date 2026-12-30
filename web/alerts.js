// Red banner and sound of the app alerts, shared by the dashboard and the driving view.
const alertEl = id => document.getElementById(id);

// The browser only allows sound after a click on the page, so the first click unlocks it.
let audio = null;
let mutedAlerts = [];
let soundedAlerts = [];
let lastBeep = 0;

function unlockAudio() {
  audio ??= new AudioContext();
  return audio.resume();
}
document.addEventListener("click", unlockAudio);

function beep() {
  if (audio?.state !== "running") return false;
  for (const start of [0, 0.25, 0.5]) {
    const tone = audio.createOscillator();
    const volume = audio.createGain();
    tone.type = "square";
    tone.frequency.value = 880;
    volume.gain.value = 0.2;
    tone.connect(volume).connect(audio.destination);
    tone.start(audio.currentTime + start);
    tone.stop(audio.currentTime + start + 0.15);
  }
  return true;
}

function renderAlerts(state) {
  const alerts = state.app_alerts ?? [];
  mutedAlerts = mutedAlerts.filter(alert => alerts.includes(alert));
  soundedAlerts = soundedAlerts.filter(alert => alerts.includes(alert));
  const audible = alerts.filter(alert => !mutedAlerts.includes(alert));
  const fresh = audible.some(alert => !soundedAlerts.includes(alert));
  // Alerts repeat every 5 s. Without a connection they sound once, so a parked car stays quiet.
  const repeat = audible.length && !state.reconnecting && Date.now() - lastBeep >= 5000;
  const wanted = state.preferences?.alert_sound !== "no";
  if (wanted && (fresh || repeat) && beep()) {
    lastBeep = Date.now();
    soundedAlerts = alerts;
  }
  alertEl("alert-banner").hidden = !alerts.length;
  const blocked = wanted && audible.length && audio?.state !== "running";
  const text = alerts.map(alert => alert.replace("Alerta da app · ", "")).join(" · ")
    + (blocked ? " · Clica na página para ativar o som" : "");
  // Screen readers announce every change of an alert, so leave an unchanged text alone.
  if (alertEl("alert-text").textContent !== text) alertEl("alert-text").textContent = text;
  alertEl("alert-mute").hidden = !wanted || !audible.length;
  alertEl("alert-mute").onclick = () => {
    mutedAlerts = alerts;
    alertEl("alert-mute").hidden = true;
  };
}
