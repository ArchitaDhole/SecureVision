import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import "./App.css";

const API_URL = import.meta.env.DEV
  ? "http://127.0.0.1:8000"
  : window.location.origin;
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function formatDate(value) {
  if (!value) return "Unknown time";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString();
}

function getEventTitle(event) {
  return event.message || event.event || event.event_type || event.type ||
    event.status || "Security event";
}

function getEventPerson(event) {
  return event.name || event.person_name || event.identity || event.label ||
    "Unidentified";
}

function getSimilarity(event) {
  const value = event.similarity ?? event.confidence;
  return value === undefined || value === null || value === ""
    ? null
    : Number(value);
}

function localDateKey(value) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

function formatUptime(seconds) {
  const total = Math.max(0, Number(seconds) || 0);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;

  if (hours) return `${hours}h ${minutes}m`;
  if (minutes) return `${minutes}m ${secs}s`;
  return `${secs}s`;
}

function escapeCSV(value) {
  return `"${String(value ?? "").replace(/"/g, '""')}"`;
}

function App() {
  const [events, setEvents] = useState([]);
  const [registeredUsers, setRegisteredUsers] = useState([]);
  const [emailSettings, setEmailSettings] = useState({
    enabled: false,
    recipient: "",
    smtp_configured: false,
    ready: false
  });
  const [emailBusy, setEmailBusy] = useState(false);
  const [emailTestBusy, setEmailTestBusy] = useState(false);
  const [sessions, setSessions] = useState([]);
  const [sessionsLoading, setSessionsLoading] = useState(false);
  const [deletingSession, setDeletingSession] = useState("");
  const [clearingSessions, setClearingSessions] = useState(false);
  const [systemStatus, setSystemStatus] = useState("Connecting...");
  const [cameraActive, setCameraActive] = useState(true);
  const [cameraStreamKey, setCameraStreamKey] = useState(0);
  const [cameraBusy, setCameraBusy] = useState(false);
  const [streamError, setStreamError] = useState(false);
  const [streamRetryCount, setStreamRetryCount] = useState(0);

  const [captureEnabled, setCaptureEnabled] = useState(false);
  const [captureBusy, setCaptureBusy] = useState(false);
  const [captureConsent, setCaptureConsent] = useState(false);
  const [selectedScreenshot, setSelectedScreenshot] = useState(null);

  const [name, setName] = useState("");
  const [consent, setConsent] = useState(false);
  const [loading, setLoading] = useState(false);
  const [deletingUser, setDeletingUser] = useState("");

  const [message, setMessage] = useState("");
  const [messageType, setMessageType] = useState("");

  // Registration messages are displayed inside the registration card.
  const [registrationMessage, setRegistrationMessage] = useState("");
  const [registrationMessageType, setRegistrationMessageType] = useState("");

  const [activeSection, setActiveSection] = useState("dashboard");
  const [refreshing, setRefreshing] = useState(false);
  const [eventFilter, setEventFilter] = useState("all");
  const [eventSearch, setEventSearch] = useState("");
  const [systemHealth, setSystemHealth] = useState(null);
  const [eventStartDate, setEventStartDate] = useState("");
  const [eventEndDate, setEventEndDate] = useState("");

  const [notificationsEnabled, setNotificationsEnabled] = useState(
    typeof Notification !== "undefined" &&
    Notification.permission === "granted"
  );

  const [soundEnabled, setSoundEnabled] = useState(false);

  const seenEventIdsRef = useRef(null);
  const audioContextRef = useRef(null);

  const showMessage = (text, type = "info") => {
    setMessage(text);
    setMessageType(type);
  };

  const showRegistrationMessage = (text, type = "info") => {
    setRegistrationMessage(text);
    setRegistrationMessageType(type);
  };

  async function waitForCameraRelease(timeoutMs = 10000) {
    const deadline = Date.now() + timeoutMs;

    while (Date.now() < deadline) {
      try {
        const response = await fetch(`${API_URL}/system-info`, {
          cache: "no-store"
        });

        if (response.ok) {
          const data = await response.json();

          if (data.camera_status === "Available") {
            return true;
          }
        }
      } catch (error) {
        console.error("Camera status check failed:", error);
      }

      await sleep(250);
    }

    throw new Error(
      "The camera is still in use. Wait a few seconds and try again."
    );
  }

  async function requestCameraStop() {
    const response = await fetch(`${API_URL}/camera/stop`, {
      method: "POST"
    });

    const data = await response.json();

    if (!response.ok) {
      throw new Error(data.detail || "Could not stop the camera.");
    }

    return data;
  }

  function playAlertSound() {
    if (!soundEnabled) return;

    try {
      const AudioContextClass =
        window.AudioContext || window.webkitAudioContext;

      if (!AudioContextClass) return;

      if (!audioContextRef.current) {
        audioContextRef.current = new AudioContextClass();
      }

      const context = audioContextRef.current;

      if (context.state === "suspended") {
        context.resume();
      }

      const oscillator = context.createOscillator();
      const gain = context.createGain();

      oscillator.type = "sine";
      oscillator.frequency.setValueAtTime(880, context.currentTime);
      oscillator.frequency.setValueAtTime(
        660,
        context.currentTime + 0.16
      );

      gain.gain.setValueAtTime(0.0001, context.currentTime);
      gain.gain.exponentialRampToValueAtTime(
        0.12,
        context.currentTime + 0.02
      );
      gain.gain.exponentialRampToValueAtTime(
        0.0001,
        context.currentTime + 0.38
      );

      oscillator.connect(gain);
      gain.connect(context.destination);

      oscillator.start();
      oscillator.stop(context.currentTime + 0.4);
    } catch (error) {
      console.warn("Alert sound could not be played:", error);
    }
  }

  async function enableAlerts() {
    if (
      typeof Notification !== "undefined" &&
      Notification.permission === "default"
    ) {
      try {
        const permission = await Notification.requestPermission();
        setNotificationsEnabled(permission === "granted");
      } catch (error) {
        console.warn("Notification permission request failed:", error);
      }
    } else if (typeof Notification !== "undefined") {
      setNotificationsEnabled(Notification.permission === "granted");
    }

    try {
      const AudioContextClass =
        window.AudioContext || window.webkitAudioContext;

      if (AudioContextClass && !audioContextRef.current) {
        audioContextRef.current = new AudioContextClass();
      }

      if (audioContextRef.current?.state === "suspended") {
        await audioContextRef.current.resume();
      }

      setSoundEnabled(true);
    } catch (error) {
      showMessage(
        "Browser sound could not be enabled. Browser notifications may still work.",
        "info"
      );
    }
  }

  function toggleAlerts() {
    if (soundEnabled) {
      setSoundEnabled(false);

      showMessage(
        "Alert sound disabled. Browser notifications still follow your browser permission.",
        "info"
      );

      return;
    }

    enableAlerts();
  }

  function notifyNewEvents(newEvents) {
    if (!newEvents.length) return;

    playAlertSound();

    if (
      typeof Notification !== "undefined" &&
      Notification.permission === "granted"
    ) {
      newEvents.slice(0, 3).forEach((event) => {
        const notification = new Notification(
          "SECUREVISION · Review required",
          {
            body: `${getEventTitle(event)} · ${formatDate(event.timestamp)}`,
            tag: event.id || `securevision-${event.timestamp}`
          }
        );

        notification.onclick = () => {
          window.focus();
          navigateTo("events");
          notification.close();
        };
      });
    }
  }

  const fetchEvents = useCallback(async () => {
    try {
      const response = await fetch(`${API_URL}/events`, {
        cache: "no-store"
      });

      if (!response.ok) {
        throw new Error("Could not fetch events.");
      }

      const data = await response.json();
      const list = Array.isArray(data) ? data : data.events || [];
      const ordered = [...list].reverse();

      if (seenEventIdsRef.current === null) {
        seenEventIdsRef.current = new Set(
          ordered.map((item) => item.id).filter(Boolean)
        );
      } else {
        const unseen = ordered.filter(
          (item) =>
            item.id && !seenEventIdsRef.current.has(item.id)
        );

        ordered.forEach((item) => {
          if (item.id) {
            seenEventIdsRef.current.add(item.id);
          }
        });

        if (unseen.length) {
          notifyNewEvents(unseen);
        }
      }

      setEvents(ordered);
      setSystemStatus("Connected");
    } catch {
      setSystemStatus("Disconnected");
    }
  }, [soundEnabled]);

  const fetchRegisteredUsers = useCallback(async () => {
    try {
      const response = await fetch(`${API_URL}/registered-users`, {
        cache: "no-store"
      });

      if (!response.ok) {
        throw new Error("Could not fetch participants.");
      }

      const data = await response.json();

      setRegisteredUsers(
        Array.isArray(data) ? data : data.users || []
      );
    } catch (error) {
      console.error("Registered users error:", error);
    }
  }, []);

  const fetchSystemHealth = useCallback(async () => {
    try {
      const response = await fetch(`${API_URL}/system-health`, {
        cache: "no-store"
      });

      if (!response.ok) {
        throw new Error("Could not fetch system health.");
      }

      const data = await response.json();

      setSystemHealth(data);

      if (typeof data.camera_active === "boolean") {
        setCameraActive(data.camera_active);
      }
    } catch (error) {
      setSystemHealth(null);
      console.error("System health error:", error);
    }
  }, []);

  const fetchCaptureMode = useCallback(async () => {
    try {
      const response = await fetch(`${API_URL}/capture-mode`, {
        cache: "no-store"
      });

      if (response.ok) {
        const data = await response.json();
        setCaptureEnabled(Boolean(data.enabled));
      }
    } catch (error) {
      console.error("Capture mode check failed:", error);
    }
  }, []);

  const fetchEmailSettings = useCallback(async () => {
    try {
      const response = await fetch(`${API_URL}/email/settings`, {
        cache: "no-store"
      });
      if (!response.ok) throw new Error("Could not fetch email settings.");
      const data = await response.json();
      setEmailSettings((current) => ({ ...current, ...data }));
    } catch (error) {
      console.error("Email settings error:", error);
    }
  }, []);

  const fetchSessions = useCallback(async () => {
    try {
      const response = await fetch(`${API_URL}/sessions`, { cache: "no-store" });
      if (!response.ok) throw new Error("Could not fetch session history.");
      const data = await response.json();
      setSessions(Array.isArray(data) ? data : data.sessions || []);
    } catch (error) {
      console.error("Session history error:", error);
    }
  }, []);

  async function deleteSession(sessionId) {
    if (!sessionId || deletingSession || clearingSessions) return;
    if (!window.confirm("Delete this session record? This cannot be undone.")) return;

    setDeletingSession(sessionId);
    try {
      const response = await fetch(
        `${API_URL}/sessions/${encodeURIComponent(sessionId)}`,
        { method: "DELETE" }
      );
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || "Could not delete session.");
      setSessions((current) => current.filter((item) => item.session_id !== sessionId));
      showMessage(data.message || "Session record deleted.", "success");
    } catch (error) {
      showMessage(error.message, "error");
      await fetchSessions();
    } finally {
      setDeletingSession("");
    }
  }

  async function deleteAllSessions() {
    if (!sessions.length || clearingSessions || deletingSession) return;
    if (!window.confirm("Delete ALL session history records, including active session records? This cannot be undone. Event history and registered participants will remain unchanged.")) return;

    setClearingSessions(true);
    try {
      const response = await fetch(`${API_URL}/sessions`, { method: "DELETE" });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || "Could not clear session history.");
      setSessions([]);
      showMessage(data.message || "All session history records deleted.", "success");
    } catch (error) {
      showMessage(error.message, "error");
      await fetchSessions();
    } finally {
      setClearingSessions(false);
    }
  }

  async function saveEmailSettings(event) {
    event.preventDefault();
    if (emailBusy) return;
    setEmailBusy(true);
    try {
      const response = await fetch(`${API_URL}/email/settings`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          enabled: Boolean(emailSettings.enabled),
          recipient: String(emailSettings.recipient || "").trim()
        })
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || "Could not save email settings.");
      setEmailSettings((current) => ({ ...current, ...data }));
      showMessage(data.message || "Email settings saved.", "success");
    } catch (error) {
      showMessage(error.message, "error");
    } finally {
      setEmailBusy(false);
    }
  }

  async function sendTestEmail() {
    if (emailTestBusy) return;
    setEmailTestBusy(true);
    try {
      const response = await fetch(`${API_URL}/email/test`, { method: "POST" });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || "Test email could not be sent.");
      showMessage(data.message || "Test email sent successfully.", "success");
    } catch (error) {
      showMessage(error.message, "error");
    } finally {
      setEmailTestBusy(false);
      fetchEmailSettings();
    }
  }

  function formatObservedDuration(seconds) {
    const total = Math.max(0, Math.floor(Number(seconds) || 0));
    const hours = Math.floor(total / 3600);
    const minutes = Math.floor((total % 3600) / 60);
    const remainingSeconds = total % 60;
    if (hours) return `${hours}h ${minutes}m ${remainingSeconds}s`;
    if (minutes) return `${minutes}m ${remainingSeconds}s`;
    return `${remainingSeconds}s`;
  }

  const refreshDashboard = useCallback(async () => {
    setRefreshing(true);

    const startTime = Date.now();

    try {
      await Promise.all([
        fetchEvents(),
        fetchRegisteredUsers(),
        fetchCaptureMode(),
        fetchSystemHealth(),
        fetchEmailSettings(),
        fetchSessions()
      ]);
    } finally {
      const elapsed = Date.now() - startTime;
      const remaining = Math.max(0, 800 - elapsed);

      await sleep(remaining);
      setRefreshing(false);
    }
  }, [
    fetchEvents,
    fetchRegisteredUsers,
    fetchCaptureMode,
    fetchSystemHealth,
    fetchEmailSettings,
    fetchSessions
  ]);

  useEffect(() => {
    refreshDashboard();

    const interval = setInterval(() => {
      fetchEvents();
      fetchRegisteredUsers();
      fetchCaptureMode();
      fetchSystemHealth();
      fetchEmailSettings();
      fetchSessions();
    }, 5000);

    return () => clearInterval(interval);
  }, [
    refreshDashboard,
    fetchEvents,
    fetchRegisteredUsers,
    fetchCaptureMode,
    fetchSystemHealth,
    fetchEmailSettings,
    fetchSessions
  ]);

  useEffect(() => {
    if (!cameraActive || !streamError || streamRetryCount >= 5) {
      return undefined;
    }

    const timeout = setTimeout(() => {
      setCameraStreamKey((key) => key + 1);
      setStreamRetryCount((count) => count + 1);
      setStreamError(false);
    }, 1500);

    return () => clearTimeout(timeout);
  }, [cameraActive, streamError, streamRetryCount]);

  async function toggleCaptureMode() {
    if (captureBusy) return;

    const nextEnabled = !captureEnabled;

    if (nextEnabled) {
      if (!cameraActive) {
        return showMessage(
          "Start the camera before enabling screenshot capture.",
          "error"
        );
      }

      if (!captureConsent) {
        return showMessage(
          "Confirm that everyone in the demo area has consented.",
          "error"
        );
      }

      const confirmed = window.confirm(
        "Enable screenshot capture?\n\nConfirm that EVERY person currently in the designated demo area has explicitly agreed. Turn capture OFF before anyone who has not consented enters."
      );

      if (!confirmed) return;
    }

    setCaptureBusy(true);

    try {
      const response = await fetch(`${API_URL}/capture-mode`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          enabled: nextEnabled,
          consent: nextEnabled
        })
      });

      const data = await response.json();

      if (!response.ok) {
        throw new Error(data.detail || "Could not update capture mode.");
      }

      setCaptureEnabled(Boolean(data.enabled));
      setCaptureConsent(false);

      showMessage(
        data.message || "Capture setting updated.",
        "success"
      );
    } catch (error) {
      showMessage(error.message, "error");
      await fetchCaptureMode();
    } finally {
      setCaptureBusy(false);
    }
  }

  async function stopCamera() {
    if (cameraBusy) return;

    setCameraBusy(true);

    try {
      await requestCameraStop();

      setCameraActive(false);
      setCaptureEnabled(false);
      setCaptureConsent(false);
      setStreamError(false);

      showMessage(
        "Camera stopped and screenshot capture disabled.",
        "success"
      );
    } catch (error) {
      showMessage(error.message, "error");
    } finally {
      setCameraBusy(false);
      fetchSystemHealth();
    }
  }

  async function startCamera() {
    if (cameraBusy) return;

    setCameraBusy(true);

    try {
      await waitForCameraRelease();

      setStreamRetryCount(0);
      setStreamError(false);
      setCameraStreamKey((key) => key + 1);
      setCameraActive(true);

      showMessage("Camera monitoring restarted.", "success");
    } catch (error) {
      showMessage(error.message, "error");
    } finally {
      setCameraBusy(false);
      fetchSystemHealth();
    }
  }

  function retryCameraManually() {
    setStreamRetryCount(0);
    setStreamError(false);
    setCameraStreamKey((key) => key + 1);
  }

  async function handleRegistration(event) {
    event.preventDefault();

    const trimmedName = name.trim();

    // All registration feedback appears inside the registration card.
    setRegistrationMessage("");

    if (!trimmedName) {
      return showRegistrationMessage(
        "Please enter a participant name.",
        "error"
      );
    }

    if (!consent) {
      return showRegistrationMessage(
        "Please confirm the participant's consent before registration.",
        "error"
      );
    }

    if (cameraActive) {
      return showRegistrationMessage(
        "Camera feed is currently running. Please stop the live camera feed above before registering a participant.",
        "error"
      );
    }

    if (loading || cameraBusy || deletingUser) return;

    setLoading(true);

    showRegistrationMessage(
      "Waiting for camera release...",
      "info"
    );

    try {
      await waitForCameraRelease();

      const response = await fetch(`${API_URL}/register-user`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: trimmedName,
          consent: true
        })
      });

      const data = await response.json();

      if (!response.ok) {
        throw new Error(
          data.detail || data.message || "Registration failed."
        );
      }

      if (data.success === false) {
        throw new Error(
          data.message || "Registration was not completed."
        );
      }

      showRegistrationMessage(
        data.message || `${trimmedName} registered successfully.`,
        "success"
      );

      setName("");
      setConsent(false);

      await fetchRegisteredUsers();
      await fetchSystemHealth();
    } catch (error) {
      showRegistrationMessage(
        error.message || "Something went wrong during registration.",
        "error"
      );
    } finally {
      setLoading(false);
    }
  }

  async function deleteRegisteredUser(userName) {
    if (
      !window.confirm(
        `Delete ${userName} from registered participants?`
      )
    ) {
      return;
    }

    if (cameraBusy || loading || deletingUser) return;

    const wasCameraActive = cameraActive;

    setDeletingUser(userName);
    setCameraBusy(true);

    try {
      await requestCameraStop();

      setCameraActive(false);
      setCaptureEnabled(false);
      setCaptureConsent(false);

      await waitForCameraRelease();

      const response = await fetch(
        `${API_URL}/registered-users/${encodeURIComponent(userName)}`,
        { method: "DELETE" }
      );

      const data = await response.json();

      if (!response.ok) {
        throw new Error(data.detail || "Could not delete participant.");
      }

      await fetchRegisteredUsers();
      await fetchSystemHealth();

      showMessage(data.message || `${userName} deleted.`, "success");
    } catch (error) {
      showMessage(error.message, "error");
    } finally {
      setDeletingUser("");
      setCameraBusy(false);

      if (wasCameraActive) {
        try {
          await waitForCameraRelease();

          setCameraStreamKey((key) => key + 1);
          setStreamRetryCount(0);
          setCameraActive(true);
        } catch (error) {
          showMessage(
            `Participant operation finished, but camera could not restart: ${error.message}`,
            "error"
          );
        }
      }

      fetchSystemHealth();
    }
  }

  async function markReviewed(eventId) {
    try {
      const response = await fetch(
        `${API_URL}/events/${encodeURIComponent(eventId)}/review`,
        { method: "POST" }
      );

      const data = await response.json();

      if (!response.ok) {
        throw new Error(data.detail || "Could not update event.");
      }

      await fetchEvents();
      showMessage("Event marked as reviewed.", "success");
    } catch (error) {
      showMessage(error.message, "error");
    }
  }

  async function deleteEvent(eventId) {
    if (
      !window.confirm(
        "Delete this event and its linked screenshot?"
      )
    ) {
      return;
    }

    try {
      const response = await fetch(
        `${API_URL}/events/${encodeURIComponent(eventId)}`,
        { method: "DELETE" }
      );

      const data = await response.json();

      if (!response.ok) {
        throw new Error(data.detail || "Could not delete event.");
      }

      if (
        selectedScreenshot &&
        events.some(
          (item) =>
            item.id === eventId &&
            item.capture_filename === selectedScreenshot
        )
      ) {
        setSelectedScreenshot(null);
      }

      await fetchEvents();
      showMessage(data.message || "Event deleted.", "success");
    } catch (error) {
      showMessage(error.message, "error");
    }
  }

  async function deleteAllEvents() {
    if (
      !window.confirm(
        "Delete ALL event logs and their linked screenshots? This cannot be undone."
      )
    ) {
      return;
    }

    try {
      const response = await fetch(`${API_URL}/events`, {
        method: "DELETE"
      });

      const data = await response.json();

      if (!response.ok) {
        throw new Error(data.detail || "Could not delete events.");
      }

      setEvents([]);
      setSelectedScreenshot(null);

      showMessage(data.message || "All event logs deleted.", "success");
    } catch (error) {
      showMessage(error.message, "error");
    }
  }

  const filteredEvents = useMemo(() => {
    const search = eventSearch.trim().toLowerCase();

    return events.filter((event) => {
      const reviewed = Boolean(event.reviewed);

      const matchesFilter =
        eventFilter === "all" ||
        (eventFilter === "pending" && !reviewed) ||
        (eventFilter === "reviewed" && reviewed);

      const searchable = [
        getEventPerson(event),
        getEventTitle(event),
        event.event_type,
        event.type,
        event.id
      ]
        .filter(Boolean)
        .join(" ")
        .toLowerCase();

      const eventDate = localDateKey(
        event.timestamp || event.time || event.created_at
      );

      const matchesStart =
        !eventStartDate || (eventDate && eventDate >= eventStartDate);

      const matchesEnd =
        !eventEndDate || (eventDate && eventDate <= eventEndDate);

      return (
        matchesFilter &&
        matchesStart &&
        matchesEnd &&
        (!search || searchable.includes(search))
      );
    });
  }, [
    events,
    eventFilter,
    eventSearch,
    eventStartDate,
    eventEndDate
  ]);

  function exportEventsCSV() {
    if (!filteredEvents.length) {
      return showMessage(
        "There are no events to export.",
        "error"
      );
    }

    const headers = [
      "Event ID",
      "Event Description",
      "Participant",
      "Review Status",
      "Timestamp",
      "Similarity Score",
      "Score Type",
      "Screenshot Available",
      "Screenshot Filename"
    ];

    const rows = filteredEvents.map((event) => [
      event.id || "",
      getEventTitle(event),
      getEventPerson(event),
      event.reviewed ? "Reviewed" : "Pending Review",
      formatDate(event.timestamp || event.time || event.created_at),
      getSimilarity(event) ?? "",
      event.score_type || "Legacy score field",
      event.capture_filename ? "Yes" : "No",
      event.capture_filename || ""
    ]);

    const csv = [headers, ...rows]
      .map((row) => row.map(escapeCSV).join(","))
      .join("\n");

    const blob = new Blob(["\uFEFF" + csv], {
      type: "text/csv;charset=utf-8;"
    });

    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");

    link.href = url;
    link.download = `securevision-events-${new Date()
      .toISOString()
      .slice(0, 10)}.csv`;

    document.body.appendChild(link);
    link.click();
    link.remove();

    URL.revokeObjectURL(url);

    showMessage(
      `${filteredEvents.length} event records exported.`,
      "success"
    );
  }

  const pendingCount = useMemo(
    () => events.filter((event) => !event.reviewed).length,
    [events]
  );

  const reviewedCount = useMemo(
    () => events.filter((event) => event.reviewed).length,
    [events]
  );

  const analytics = useMemo(() => {
    const today = new Date();
    const days = [];

    for (let offset = 6; offset >= 0; offset -= 1) {
      const day = new Date(today);

      day.setHours(0, 0, 0, 0);
      day.setDate(day.getDate() - offset);

      const key = localDateKey(day);

      const count = events.filter(
        (event) =>
          localDateKey(
            event.timestamp || event.time || event.created_at
          ) === key
      ).length;

      days.push({
        key,
        label: day.toLocaleDateString(undefined, {
          weekday: "short"
        }),
        count
      });
    }

    const lastSevenDays = events.filter((event) => {
      const key = localDateKey(
        event.timestamp || event.time || event.created_at
      );

      return key >= days[0].key && key <= days[days.length - 1].key;
    });

    return {
      days,
      lastSevenDays: lastSevenDays.length,
      pending: lastSevenDays.filter((event) => !event.reviewed).length,
      reviewed: lastSevenDays.filter((event) => Boolean(event.reviewed)).length,
      maxDaily: Math.max(1, ...days.map((day) => day.count))
    };
  }, [events]);

  function navigateTo(section) {
    setActiveSection(section);

    document.getElementById(section)?.scrollIntoView({
      behavior: "smooth",
      block: "start"
    });
  }

  const navItems = [
    ["dashboard", "▦", "Dashboard"],
    ["monitoring", "◉", "Live Monitoring"],
    ["registration", "＋", "Registration"],
    ["users", "♙", "Registered Users"],
    ["analytics", "▥", "Analytics"],
    ["health", "⌁", "System Health"],
    ["events", "▤", "Event History"],
    ["sessions", "◷", "Session History"],
    ["email", "✉", "Email Alerts"]
  ];

  return (
    <>
      <style>{`
        @keyframes securevision-refresh-spin {
          from { transform: rotate(0deg); }
          to { transform: rotate(360deg); }
        }
      `}</style>

      <div className="app-layout">
        <aside className="sidebar">
          <div className="brand">
            <div className="brand-icon">
              <span>SV</span>
            </div>

            <div className="brand-text">
              <h2>SECUREVISION</h2>
              <p>SECURITY MONITORING</p>
            </div>
          </div>

          <div className="sidebar-label">MAIN MENU</div>

          <nav className="sidebar-nav">
            {navItems.map(([id, icon, label]) => (
              <button
                key={id}
                className={
                  activeSection === id
                    ? "nav-item active"
                    : "nav-item"
                }
                onClick={() => navigateTo(id)}
              >
                <span className="nav-icon">{icon}</span>
                {label}
              </button>
            ))}
          </nav>

          <div className="sidebar-bottom">
            <div className="sidebar-status">
              <span
                className={`status-dot ${
                  systemStatus === "Connected" ? "online" : "offline"
                }`}
              />

              <div>
                <strong>System Status</strong>
                <p>{systemStatus}</p>
              </div>
            </div>

            <p className="sidebar-version">
              SECUREVISION · PROTOTYPE V1
            </p>
          </div>
        </aside>

        <main className="main-content">
          <header className="topbar">
            <div>
              <p className="topbar-eyebrow">SECURITY OPERATIONS</p>
              <h1>Monitoring Dashboard</h1>
            </div>

            <div className="topbar-right">
              <button
                className="alert-enable-button"
                onClick={toggleAlerts}
              >
                {soundEnabled
                  ? "Disable Sound"
                  : notificationsEnabled
                    ? "Enable Sound"
                    : "Enable Alerts"}
              </button>

              <div className="connection-indicator">
                <span
                  className={`status-dot ${
                    systemStatus === "Connected" ? "online" : "offline"
                  }`}
                />
                {systemStatus}
              </div>

              <button
                className="refresh-button"
                onClick={refreshDashboard}
                disabled={refreshing}
                aria-busy={refreshing}
                title={
                  refreshing
                    ? "Refreshing dashboard data"
                    : "Refresh dashboard"
                }
              >
                <span
                  aria-hidden="true"
                  style={{
                    display: "inline-block",
                    marginRight: 6,
                    animation: refreshing
                      ? "securevision-refresh-spin 0.8s linear infinite"
                      : "none"
                  }}
                >
                  ↻
                </span>

                {refreshing ? "Refreshing..." : "Refresh"}
              </button>
            </div>
          </header>

          {message && (
            <div className={`message-banner ${messageType}`}>
              <span>{message}</span>

              <button
                className="message-close"
                onClick={() => setMessage("")}
                aria-label="Dismiss message"
              >
                ×
              </button>
            </div>
          )}

          <section id="dashboard" className="dashboard-section">
            <div className="welcome-section">
              <div>
                <p className="section-eyebrow">OVERVIEW</p>
                <h2>Security Overview</h2>

                <p className="welcome-description">
                  Monitor your designated demo area and review recorded events.
                </p>
              </div>

              <div className="system-pill">
                <span
                  className={`status-dot ${
                    systemStatus === "Connected" ? "online" : "offline"
                  }`}
                />

                {systemStatus === "Connected"
                  ? "SYSTEM ONLINE"
                  : "SYSTEM OFFLINE"}
              </div>
            </div>

            <div className="stats-grid">
              {[
                ["TOTAL EVENTS", events.length, "Recorded security events", "▤", "cyan"],
                ["PENDING REVIEW", pendingCount, "Events awaiting review", "◷", "orange"],
                ["REVIEWED EVENTS", reviewedCount, "Events marked as reviewed", "✓", "green"],
                ["REGISTERED USERS", registeredUsers.length, "Consenting demo participants", "♙", "purple"]
              ].map(([label, value, description, icon, color]) => (
                <div className="stat-card" key={label}>
                  <div className="stat-top">
                    <span className="stat-label">{label}</span>
                    <span className={`stat-icon ${color}`}>{icon}</span>
                  </div>

                  <h3>{value}</h3>
                  <p>{description}</p>
                </div>
              ))}
            </div>
          </section>

          <section id="monitoring" className="content-section">
            <div className="section-heading">
              <div>
                <p className="section-eyebrow">CAMERA FEED</p>
                <h2>Live Monitoring</h2>
              </div>

              <span className="live-badge">
                <span
                  className={`status-dot ${
                    cameraActive && !streamError ? "online" : "offline"
                  }`}
                />

                {cameraActive ? " LIVE" : " STOPPED"}
              </span>
            </div>

            <div className="monitoring-card">
              <div className="camera-header">
                <div>
                  <h3>Camera 01</h3>
                  <p>Primary monitoring camera</p>
                </div>

                <span className="camera-status">
                  {cameraActive
                    ? streamError
                      ? "Reconnecting..."
                      : "● Active"
                    : "○ Inactive"}
                </span>
              </div>

              <div className="camera-view">
                {cameraActive && streamRetryCount < 5 ? (
                  <img
                    key={cameraStreamKey}
                    src={`${API_URL}/camera-stream?session=${cameraStreamKey}`}
                    alt="Live camera feed"
                    className="camera-feed"
                    onLoad={() => {
                      setStreamError(false);
                      setStreamRetryCount(0);
                    }}
                    onError={() => setStreamError(true)}
                  />
                ) : (
                  <div className="camera-placeholder">
                    <div className="camera-placeholder-icon">◉</div>

                    <h3>
                      {cameraActive
                        ? "Camera feed unavailable"
                        : "Camera feed stopped"}
                    </h3>

                    <p>
                      {cameraActive
                        ? "Automatic retries were unsuccessful. Check the camera connection."
                        : "Start monitoring to view the live camera feed."}
                    </p>

                    {cameraActive && (
                      <button
                        className="refresh-button"
                        style={{ marginTop: 14 }}
                        onClick={retryCameraManually}
                      >
                        Retry Feed
                      </button>
                    )}
                  </div>
                )}
              </div>

              <div className="camera-footer">
                <div className="camera-info">
                  <span
                    className={`status-dot ${
                      cameraActive && !streamError ? "online" : "offline"
                    }`}
                  />

                  {cameraActive
                    ? streamError
                      ? `Reconnecting (${streamRetryCount}/5)`
                      : "Receiving camera feed"
                    : "Camera feed paused"}
                </div>

                <button
                  className={
                    cameraActive
                      ? "control-button stop-button"
                      : "control-button start-button"
                  }
                  onClick={cameraActive ? stopCamera : startCamera}
                  disabled={
                    loading || Boolean(deletingUser) || cameraBusy
                  }
                >
                  {cameraBusy
                    ? "Please wait..."
                    : cameraActive
                      ? "Stop Feed"
                      : "Start Feed"}
                </button>
              </div>

              <div
                style={{
                  padding: 20,
                  borderTop: "1px solid rgba(255,255,255,0.08)"
                }}
              >
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    flexWrap: "wrap",
                    gap: 12,
                    marginBottom: 14
                  }}
                >
                  <div>
                    <h3 style={{ margin: 0 }}>
                      Event Screenshot Capture
                    </h3>

                    <p
                      style={{
                        margin: "6px 0 0",
                        fontSize: 13,
                        opacity: 0.7
                      }}
                    >
                      Save a screenshot when a new review event is detected.
                    </p>
                  </div>

                  <span
                    style={{
                      padding: "7px 12px",
                      borderRadius: 20,
                      fontSize: 12,
                      fontWeight: 700,
                      background: captureEnabled
                        ? "rgba(34,197,94,0.14)"
                        : "rgba(148,163,184,0.12)",
                      color: captureEnabled ? "#4ade80" : "#94a3b8"
                    }}
                  >
                    {captureEnabled ? "● CAPTURE ON" : "○ CAPTURE OFF"}
                  </span>
                </div>

                {!captureEnabled && (
                  <label
                    style={{
                      display: "flex",
                      alignItems: "flex-start",
                      gap: 10,
                      fontSize: 13,
                      lineHeight: 1.6,
                      marginBottom: 14,
                      cursor: "pointer"
                    }}
                  >
                    <input
                      type="checkbox"
                      checked={captureConsent}
                      onChange={(event) =>
                        setCaptureConsent(event.target.checked)
                      }
                      disabled={!cameraActive || captureBusy}
                      style={{ marginTop: 3 }}
                    />

                    <span>
                      I confirm that everyone currently in the designated demo
                      area has explicitly agreed to screenshot capture.
                    </span>
                  </label>
                )}

                {captureEnabled && (
                  <div
                    style={{
                      padding: 12,
                      borderRadius: 8,
                      background: "rgba(234,179,8,0.10)",
                      border: "1px solid rgba(234,179,8,0.25)",
                      color: "#facc15",
                      fontSize: 13,
                      lineHeight: 1.6,
                      marginBottom: 14
                    }}
                  >
                    Capture is ON. Keep only consenting volunteers in the
                    designated demo area. Disable capture before anyone else
                    enters.
                  </div>
                )}

                <button
                  onClick={toggleCaptureMode}
                  disabled={
                    captureBusy ||
                    (!captureEnabled && (!cameraActive || !captureConsent))
                  }
                  style={{
                    padding: "11px 18px",
                    borderRadius: 7,
                    border: 0,
                    cursor: "pointer",
                    fontWeight: 700,
                    color: "#fff",
                    background: captureEnabled ? "#b45309" : "#0891b2",
                    opacity:
                      captureBusy ||
                      (!captureEnabled && (!cameraActive || !captureConsent))
                        ? 0.5
                        : 1
                  }}
                >
                  {captureBusy
                    ? "Updating..."
                    : captureEnabled
                      ? "Disable Screenshot Capture"
                      : "Enable Screenshot Capture"}
                </button>

                <p
                  style={{
                    fontSize: 12,
                    opacity: 0.6,
                    margin: "12px 0 0",
                    lineHeight: 1.5
                  }}
                >
                  Screenshots are stored locally. Capture starts OFF and is
                  disabled automatically when monitoring stops.
                </p>
              </div>
            </div>
          </section>

          <section id="registration" className="content-section">
            <div className="section-heading">
              <div>
                <p className="section-eyebrow">PARTICIPANT MANAGEMENT</p>
                <h2>Register Volunteer</h2>
              </div>
            </div>

            <div className="form-card">
              <div className="form-intro">
                <div className="form-icon">＋</div>

                <div>
                  <h3>New Participant Registration</h3>
                  <p>
                    Register a consenting participant for the demonstration.
                  </p>
                </div>
              </div>

              <form onSubmit={handleRegistration}>
                <label htmlFor="volunteer-name">
                  Participant Name
                </label>

                <input
                  id="volunteer-name"
                  type="text"
                  placeholder="Enter participant name"
                  value={name}
                  onChange={(event) => {
                    setName(event.target.value);
                    setRegistrationMessage("");
                  }}
                  disabled={loading}
                />

                <label className="consent-label">
                  <input
                    type="checkbox"
                    checked={consent}
                    onChange={(event) => {
                      setConsent(event.target.checked);
                      setRegistrationMessage("");
                    }}
                    disabled={loading}
                  />

                  <span>
                    I confirm that the participant has given consent for their
                    face data to be used in this demonstration.
                  </span>
                </label>

                <p className="form-note">
                  Registration uses the camera connected to the backend
                  computer. Follow the instructions in the registration window.
                </p>

                {registrationMessage && (
                  <div
                    className={`message-banner ${registrationMessageType}`}
                    role="status"
                    aria-live="polite"
                    style={{
                      marginTop: 16,
                      marginBottom: 16
                    }}
                  >
                    <span>{registrationMessage}</span>

                    <button
                      type="button"
                      className="message-close"
                      onClick={() => setRegistrationMessage("")}
                      aria-label="Dismiss registration message"
                    >
                      ×
                    </button>
                  </div>
                )}

                <button
                  type="submit"
                  className="primary-button"
                  disabled={
                    loading || Boolean(deletingUser) || cameraBusy
                  }
                >
                  {loading ? "Registering..." : "Register Participant"}
                </button>
              </form>
            </div>
          </section>

          <section id="users" className="content-section">
            <div className="section-heading">
              <div>
                <p className="section-eyebrow">PARTICIPANT DATABASE</p>
                <h2>Registered Users</h2>
              </div>

              <span className="count-label">
                {registeredUsers.length} registered
              </span>
            </div>

            <div className="table-card">
              {registeredUsers.length === 0 ? (
                <div className="empty-state">
                  <div className="empty-icon">♙</div>
                  <h3>No registered participants</h3>
                  <p>Registered participants will appear here.</p>
                </div>
              ) : (
                <div className="users-list">
                  {registeredUsers.map((user, index) => {
                    const userName =
                      typeof user === "string"
                        ? user
                        : user.name || user.label || "Unnamed participant";

                    return (
                      <div
                        className="user-row"
                        key={`${userName}-${index}`}
                      >
                        <div className="user-avatar">
                          {userName.charAt(0).toUpperCase()}
                        </div>

                        <div className="user-details">
                          <strong>{userName}</strong>

                          <span>
                            {typeof user === "object" && user.samples
                              ? `${user.samples} face samples`
                              : "Registered participant"}
                          </span>

                          <span>
                            Registered:{" "}
                            {typeof user === "object" && user.registered_at
                              ? formatDate(user.registered_at)
                              : "Date not recorded"}
                          </span>
                        </div>

                        <span className="user-status">Registered</span>

                        <button
                          className="delete-button"
                          onClick={() => deleteRegisteredUser(userName)}
                          disabled={
                            Boolean(deletingUser) || loading || cameraBusy
                          }
                        >
                          {deletingUser === userName
                            ? "Deleting..."
                            : "Delete"}
                        </button>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          </section>

          <section id="email" className="content-section">
            <div className="section-heading">
              <div>
                <p className="section-eyebrow">NOTIFICATION SETTINGS</p>
                <h2>Email Alerts</h2>
              </div>
              <span className={`live-badge`}>
                <span className={`status-dot ${emailSettings.ready ? "online" : "offline"}`} />
                {emailSettings.ready ? " EMAIL READY" : " NOT READY"}
              </span>
            </div>

            <div className="health-details-card" style={{ padding: 22 }}>
              <div style={{ display: "flex", flexWrap: "wrap", gap: 12, marginBottom: 18 }}>
                <div className="health-card" style={{ flex: "1 1 180px" }}>
                  <span className={`health-indicator ${emailSettings.smtp_configured ? "healthy" : "unhealthy"}`} />
                  <div><span>SMTP CONNECTION</span><strong>{emailSettings.smtp_configured ? "Configured" : "Not configured"}</strong></div>
                </div>
                <div className="health-card" style={{ flex: "1 1 180px" }}>
                  <span className={`health-indicator ${emailSettings.enabled ? "healthy" : "idle"}`} />
                  <div><span>EMAIL NOTIFICATIONS</span><strong>{emailSettings.enabled ? "Enabled" : "Disabled"}</strong></div>
                </div>
              </div>

              <form onSubmit={saveEmailSettings} style={{ display: "grid", gap: 16, maxWidth: 680 }}>
                <label style={{ display: "flex", alignItems: "center", gap: 10, color: "#e5e7eb", fontWeight: 600 }}>
                  <input
                    type="checkbox"
                    checked={Boolean(emailSettings.enabled)}
                    onChange={(event) => setEmailSettings((current) => ({ ...current, enabled: event.target.checked }))}
                    style={{ width: 17, height: 17, accentColor: "#22d3ee" }}
                  />
                  Enable automatic email alerts for new unmatched-face sessions
                </label>

                <label style={{ display: "grid", gap: 7, color: "#aab6c8", fontSize: 13 }}>
                  Alert recipient email
                  <input
                    type="email"
                    required
                    value={emailSettings.recipient || ""}
                    onChange={(event) => setEmailSettings((current) => ({ ...current, recipient: event.target.value }))}
                    placeholder="name@example.com"
                    style={{ width: "100%", boxSizing: "border-box", background: "#0b1220", color: "#f3f4f6", border: "1px solid rgba(148,163,184,.25)", borderRadius: 8, padding: "12px 13px", outline: "none" }}
                  />
                </label>

                <div style={{ display: "flex", flexWrap: "wrap", gap: 10 }}>
                  <button className="review-button" type="submit" disabled={emailBusy}>
                    {emailBusy ? "Saving..." : "Save Email Settings"}
                  </button>
                  <button className="review-button" type="button" onClick={sendTestEmail} disabled={emailTestBusy || !emailSettings.smtp_configured || !emailSettings.recipient}>
                    {emailTestBusy ? "Sending..." : "Send Test Email"}
                  </button>
                </div>
                <p className="form-note" style={{ margin: 0 }}>SMTP credentials remain in the local backend configuration file and are never displayed here.</p>
              </form>
            </div>
          </section>

          <section id="sessions" className="content-section">
            <div className="section-heading">
              <div>
                <p className="section-eyebrow">TRACKING RECORDS</p>
                <h2>Session History</h2>
              </div>
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                <button className="review-button" onClick={async () => { setSessionsLoading(true); await fetchSessions(); setSessionsLoading(false); }} disabled={sessionsLoading || clearingSessions || Boolean(deletingSession)}>
                  {sessionsLoading ? "Refreshing..." : "Refresh Sessions"}
                </button>
                <button
                  type="button"
                  onClick={deleteAllSessions}
                  disabled={!sessions.length || clearingSessions || Boolean(deletingSession)}
                  style={{ border: "1px solid rgba(248,113,113,.45)", background: "rgba(127,29,29,.22)", color: "#fca5a5", borderRadius: 7, padding: "9px 13px", cursor: sessions.length ? "pointer" : "not-allowed", opacity: sessions.length ? 1 : .45, fontWeight: 600 }}
                >
                  {clearingSessions ? "Deleting..." : "Clear All Sessions"}
                </button>
              </div>
            </div>

            <p className="welcome-description" style={{ marginBottom: 18 }}>Each session represents one continuous camera-observed period. Duration is approximate and does not establish a person's identity or intent.</p>

            {sessions.length === 0 ? (
              <div className="empty-state">No tracking sessions recorded yet.</div>
            ) : (
              <div style={{ display: "grid", gap: 14 }}>
                {sessions.map((session) => (
                  <article className="health-details-card" key={session.session_id} style={{ padding: 20 }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10, marginBottom: 15 }}>
                      <div>
                        <h3 style={{ margin: 0, color: "#e5e7eb" }}>Session {String(session.session_id || "").slice(0, 8)}</h3>
                        <p className="form-note" style={{ margin: "5px 0 0" }}>{session.session_id || "Session ID unavailable"}</p>
                      </div>
                      <div style={{ display: "flex", alignItems: "center", gap: 9, flexWrap: "wrap" }}>
                        <span className={`event-status ${session.status === "Active" ? "pending" : "reviewed"}`}>{session.status || "Unknown"}</span>
                        <button
                          type="button"
                          onClick={() => deleteSession(session.session_id)}
                          disabled={deletingSession === session.session_id || clearingSessions || Boolean(deletingSession)}
                          style={{ border: "1px solid rgba(248,113,113,.4)", background: "rgba(127,29,29,.18)", color: "#fca5a5", borderRadius: 6, padding: "7px 10px", cursor: "pointer", fontSize: 12, fontWeight: 600, opacity: deletingSession && deletingSession !== session.session_id ? .5 : 1 }}
                        >
                          {deletingSession === session.session_id ? "Deleting..." : "Delete Session"}
                        </button>
                      </div>
                    </div>

                    <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))", gap: 12 }}>
                      {[
                        ["First detected", session.first_detected_at],
                        ["Last observed", session.last_seen_at],
                        ["Departed", session.departed_at],
                        ["Observed duration", formatObservedDuration(session.observed_duration_seconds)],
                        ["Emails sent", session.notification_count ?? 0],
                        ["Email status", session.notification_status || "Not recorded"]
                      ].map(([label, value]) => (
                        <div key={label} style={{ background: "rgba(15,23,42,.55)", border: "1px solid rgba(148,163,184,.12)", borderRadius: 8, padding: 12 }}>
                          <span style={{ display: "block", color: "#8190a5", fontSize: 11, textTransform: "uppercase", letterSpacing: ".07em", marginBottom: 6 }}>{label}</span>
                          <strong style={{ color: "#e5e7eb", fontSize: 13, overflowWrap: "anywhere" }}>
                            {label === "First detected" || label === "Last observed" || label === "Departed" ? (value ? formatDate(value) : "—") : value}
                          </strong>
                        </div>
                      ))}
                    </div>

                    {Array.isArray(session.notification_history) && session.notification_history.length > 0 && (
                      <div style={{ marginTop: 16 }}>
                        <h4 style={{ color: "#cbd5e1", margin: "0 0 9px", fontSize: 13 }}>Email delivery history</h4>
                        <div style={{ display: "grid", gap: 7 }}>
                          {session.notification_history.map((item, index) => (
                            <div key={`${session.session_id}-${index}`} style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: 8, padding: "9px 11px", background: "rgba(15,23,42,.45)", borderRadius: 7, fontSize: 12 }}>
                              <span style={{ color: "#cbd5e1" }}>{item.type || "Notification"} · {formatDate(item.timestamp)}</span>
                              <span style={{ color: item.status === "Sent" ? "#4ade80" : "#fbbf24" }}>{item.status || "Unknown"}{item.details ? ` · ${item.details}` : ""}</span>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}
                  </article>
                ))}
              </div>
            )}
          </section>

          <section id="analytics" className="content-section">
            <div className="section-heading">
              <div>
                <p className="section-eyebrow">ACTIVITY INSIGHTS</p>
                <h2>Security Analytics</h2>
              </div>

              <span className="count-label">Last 7 days</span>
            </div>

            <div className="analytics-summary-grid">
              <div className="analytics-summary-card">
                <span>EVENTS · 7 DAYS</span>
                <strong>{analytics.lastSevenDays}</strong>
              </div>

              <div className="analytics-summary-card">
                <span>PENDING REVIEW</span>
                <strong>{analytics.pending}</strong>
              </div>

              <div className="analytics-summary-card">
                <span>REVIEWED</span>
                <strong>{analytics.reviewed}</strong>
              </div>
            </div>

            <div className="analytics-chart-card">
              <div className="analytics-chart-heading">
                <div>
                  <h3>Daily event activity</h3>
                  <p>Counts are calculated from saved event records.</p>
                </div>

                <span className="chart-legend">
                  <i /> Events
                </span>
              </div>

              <div className="analytics-bars">
                {analytics.days.map((day) => (
                  <div className="analytics-bar-column" key={day.key}>
                    <strong>{day.count}</strong>

                    <div className="analytics-bar-track">
                      <div
                        className="analytics-bar"
                        style={{
                          height: `${
                            Math.max(
                              day.count ? 8 : 0,
                              (day.count / analytics.maxDaily) * 100
                            )
                          }%`
                        }}
                      />
                    </div>

                    <span>{day.label}</span>
                  </div>
                ))}
              </div>

              <p className="form-note">
                Analytics reflect only events currently stored in the local
                event log. Deleted events are not included.
              </p>
            </div>
          </section>

          <section id="health" className="content-section">
            <div className="section-heading">
              <div>
                <p className="section-eyebrow">DIAGNOSTICS</p>
                <h2>System Health</h2>
              </div>

              <button
                className="refresh-button"
                onClick={fetchSystemHealth}
              >
                ↻ Check Now
              </button>
            </div>

            <div className="health-grid">
              <div className="health-card">
                <span
                  className={`health-indicator ${
                    systemHealth?.backend_status === "Online"
                      ? "healthy"
                      : "unhealthy"
                  }`}
                />

                <div>
                  <span>BACKEND</span>
                  <strong>
                    {systemHealth?.backend_status || "Unavailable"}
                  </strong>
                </div>
              </div>

              <div className="health-card">
                <span
                  className={`health-indicator ${
                    systemHealth?.camera_active ? "healthy" : "idle"
                  }`}
                />

                <div>
                  <span>CAMERA</span>
                  <strong>
                    {systemHealth?.camera_status || "Unknown"}
                  </strong>
                </div>
              </div>

              <div className="health-card">
                <span
                  className={`health-indicator ${
                    systemHealth?.models_ready ? "healthy" : "unhealthy"
                  }`}
                />

                <div>
                  <span>FACE MODELS</span>
                  <strong>
                    {systemHealth?.models_ready ? "Ready" : "Check files"}
                  </strong>
                </div>
              </div>

              <div className="health-card">
                <span
                  className={`health-indicator ${
                    systemHealth?.event_log_available ? "healthy" : "idle"
                  }`}
                />

                <div>
                  <span>EVENT STORAGE</span>
                  <strong>
                    {systemHealth?.event_log_available
                      ? "Available"
                      : "Not created yet"}
                  </strong>
                </div>
              </div>
            </div>

            <div className="health-details-card">
              <div className="health-detail-row">
                <span>Registered people</span>
                <strong>
                  {systemHealth?.registered_people ?? "—"}
                </strong>
              </div>

              <div className="health-detail-row">
                <span>Stored face samples</span>
                <strong>
                  {systemHealth?.registered_samples ?? "—"}
                </strong>
              </div>

              <div className="health-detail-row">
                <span>Camera frames received</span>
                <strong>
                  {systemHealth?.camera_frame_count ?? "—"}
                </strong>
              </div>

              <div className="health-detail-row">
                <span>Backend uptime</span>
                <strong>
                  {systemHealth
                    ? formatUptime(systemHealth.uptime_seconds)
                    : "—"}
                </strong>
              </div>

              <div className="health-detail-row">
                <span>Last camera frame</span>
                <strong>
                  {systemHealth?.last_camera_frame_at
                    ? formatDate(systemHealth.last_camera_frame_at)
                    : "No frame recorded this session"}
                </strong>
              </div>

              <div className="health-detail-row">
                <span>Screenshot capture</span>
                <strong>
                  {systemHealth?.screenshot_capture_enabled
                    ? "Enabled"
                    : "Disabled"}
                </strong>
              </div>

              {systemHealth?.camera_last_error && (
                <p className="health-error">
                  {systemHealth.camera_last_error}
                </p>
              )}

              {systemHealth?.detection_models &&
                Object.entries(systemHealth.detection_models).map(
                  ([model, ready]) => (
                    <div className="health-detail-row" key={model}>
                      <span>{model}</span>
                      <strong>{ready ? "File found" : "Missing"}</strong>
                    </div>
                  )
                )}

              <p className="form-note">
                Health information is diagnostic telemetry, not a guarantee
                of recognition accuracy or production readiness.
              </p>
            </div>
          </section>

          <section id="events" className="content-section">
            <div className="section-heading">
              <div>
                <p className="section-eyebrow">SYSTEM ACTIVITY</p>
                <h2>Event Logs</h2>
              </div>

              <div className="event-heading-actions">
                <span className="count-label">
                  {events.length} total
                </span>

                <button
                  className="delete-all-button"
                  onClick={deleteAllEvents}
                  disabled={!events.length}
                >
                  Delete All
                </button>
              </div>
            </div>

            <div className="events-card">
              <div className="event-tools">
                <div className="event-search-wrap">
                  <span className="event-search-icon">⌕</span>

                  <input
                    className="event-search"
                    type="search"
                    placeholder="Search participant or event..."
                    value={eventSearch}
                    onChange={(event) => setEventSearch(event.target.value)}
                  />

                  {eventSearch && (
                    <button
                      className="clear-search-button"
                      onClick={() => setEventSearch("")}
                      aria-label="Clear search"
                    >
                      ×
                    </button>
                  )}
                </div>

                <div className="event-tool-bottom">
                  <div className="event-filter-group">
                    {[
                      ["all", `All (${events.length})`],
                      ["pending", `Pending (${pendingCount})`],
                      ["reviewed", `Reviewed (${reviewedCount})`]
                    ].map(([value, label]) => (
                      <button
                        key={value}
                        className={
                          eventFilter === value
                            ? "filter-button active"
                            : "filter-button"
                        }
                        onClick={() => setEventFilter(value)}
                      >
                        {label}
                      </button>
                    ))}
                  </div>

                  <button
                    className="export-button"
                    onClick={exportEventsCSV}
                    disabled={!filteredEvents.length}
                  >
                    ↓ Export CSV ({filteredEvents.length})
                  </button>
                </div>

                <div className="event-date-filters">
                  <label>
                    From
                    <input
                      type="date"
                      value={eventStartDate}
                      onChange={(event) =>
                        setEventStartDate(event.target.value)
                      }
                    />
                  </label>

                  <label>
                    To
                    <input
                      type="date"
                      value={eventEndDate}
                      min={eventStartDate || undefined}
                      onChange={(event) =>
                        setEventEndDate(event.target.value)
                      }
                    />
                  </label>

                  {(eventStartDate || eventEndDate) && (
                    <button
                      className="filter-button"
                      onClick={() => {
                        setEventStartDate("");
                        setEventEndDate("");
                      }}
                    >
                      Clear dates
                    </button>
                  )}
                </div>

                <p className="event-result-count">
                  Showing {filteredEvents.length} of {events.length} events
                </p>
              </div>

              {!events.length ? (
                <div className="empty-state">
                  <div className="empty-icon">▤</div>
                  <h3>No events recorded</h3>
                  <p>New monitoring events will appear here.</p>
                </div>
              ) : !filteredEvents.length ? (
                <div className="empty-state">
                  <div className="empty-icon">⌕</div>
                  <h3>No matching events</h3>
                  <p>
                    Try changing your search or selecting another filter.
                  </p>

                  <button
                    className="refresh-button"
                    style={{ marginTop: 15 }}
                    onClick={() => {
                      setEventSearch("");
                      setEventFilter("all");
                      setEventStartDate("");
                      setEventEndDate("");
                    }}
                  >
                    Clear Filters
                  </button>
                </div>
              ) : (
                <div className="events-list">
                  {filteredEvents.map((event, index) => {
                    const eventId = event.id;
                    const reviewed = Boolean(event.reviewed);
                    const similarity = getSimilarity(event);

                    return (
                      <article
                        className="event-row"
                        key={
                          eventId ||
                          `${event.timestamp || "event"}-${index}`
                        }
                      >
                        <div
                          className={`event-indicator ${
                            reviewed ? "reviewed" : "pending"
                          }`}
                        >
                          {reviewed ? "✓" : "!"}
                        </div>

                        <div className="event-main">
                          <div className="event-title-line">
                            <h3>{getEventTitle(event)}</h3>

                            <span
                              className={`event-status ${
                                reviewed ? "reviewed" : "pending"
                              }`}
                            >
                              {reviewed ? "Reviewed" : "Pending review"}
                            </span>

                            {event.capture_filename && (
                              <span className="screenshot-tag">
                                ▣ Screenshot
                              </span>
                            )}
                          </div>

                          <p className="event-person">
                            Participant: {getEventPerson(event)}
                          </p>

                          <div className="event-meta">
                            <span>
                              {formatDate(
                                event.timestamp ||
                                event.time ||
                                event.created_at
                              )}
                            </span>

                            {similarity !== null &&
                              Number.isFinite(similarity) && (
                                <span>
                                  Similarity: {similarity.toFixed(3)} (cosine score)
                                </span>
                              )}
                          </div>
                        </div>

                        <div className="event-actions">
                          {event.capture_filename && (
                            <button
                              className="review-button"
                              onClick={() =>
                                setSelectedScreenshot(event.capture_filename)
                              }
                            >
                              View Screenshot
                            </button>
                          )}

                          {!event.capture_filename &&
                            String(getEventTitle(event))
                              .toLowerCase()
                              .includes("review") && (
                              <span className="no-screenshot-label">
                                No screenshot
                              </span>
                            )}

                          {!reviewed && eventId && (
                            <button
                              className="review-button"
                              onClick={() => markReviewed(eventId)}
                            >
                              Mark Reviewed
                            </button>
                          )}

                          {eventId && (
                            <button
                              className="delete-button"
                              onClick={() => deleteEvent(eventId)}
                            >
                              Delete
                            </button>
                          )}
                        </div>
                      </article>
                    );
                  })}
                </div>
              )}
            </div>
          </section>

          <footer className="footer">
            <span>SECUREVISION</span>

            <span>
              CCTV Security Monitoring & Alert System · Prototype V1
            </span>

            <span>Developed by Archita Chhaya Mahesh Dhole</span>
          </footer>
        </main>

        {selectedScreenshot && (
          <div
            onClick={() => setSelectedScreenshot(null)}
            style={{
              position: "fixed",
              inset: 0,
              zIndex: 9999,
              background: "rgba(0,0,0,0.85)",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              padding: 20
            }}
          >
            <div
              onClick={(event) => event.stopPropagation()}
              style={{
                position: "relative",
                width: "min(900px, 100%)",
                maxHeight: "90vh",
                background: "#111827",
                border: "1px solid rgba(255,255,255,0.12)",
                borderRadius: 12,
                padding: 18,
                overflow: "auto"
              }}
            >
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  gap: 12,
                  marginBottom: 15
                }}
              >
                <div>
                  <h3 style={{ margin: 0 }}>Event Screenshot</h3>

                  <p
                    style={{
                      fontSize: 12,
                      opacity: 0.6,
                      margin: "5px 0 0",
                      wordBreak: "break-all"
                    }}
                  >
                    {selectedScreenshot}
                  </p>
                </div>

                <button
                  onClick={() => setSelectedScreenshot(null)}
                  aria-label="Close screenshot"
                  style={{
                    border: 0,
                    background: "rgba(255,255,255,0.1)",
                    color: "#fff",
                    borderRadius: 7,
                    padding: "8px 13px",
                    cursor: "pointer",
                    fontSize: 20
                  }}
                >
                  ×
                </button>
              </div>

              <img
                src={`${API_URL}/captures/${encodeURIComponent(
                  selectedScreenshot
                )}`}
                alt="Saved event screenshot"
                style={{
                  display: "block",
                  width: "100%",
                  maxHeight: "70vh",
                  objectFit: "contain",
                  borderRadius: 8,
                  background: "#000"
                }}
                onError={() => {
                  showMessage(
                    "Could not load this screenshot. It may have been deleted.",
                    "error"
                  );

                  setSelectedScreenshot(null);
                }}
              />
            </div>
          </div>
        )}
      </div>
    </>
  );
}

export default App;