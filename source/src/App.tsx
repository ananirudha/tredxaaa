import { useCallback, useEffect, useState } from "react";
import { AuthPage } from "./auth/AuthPage";
import { Header } from "./components/Header";
import { Sidebar } from "./components/Sidebar";
import { auth, refreshSession, setSignedOutHandler, type Me } from "./lib/api";
import { notificationsApi } from "./lib/notifications";
import { Agents } from "./pages/Agents";
import { Clearance } from "./pages/Clearance";
import { Compliance } from "./pages/Compliance";
import { Documents } from "./pages/Documents";
import { Marketplace } from "./pages/Marketplace";
import { Messages } from "./pages/Messages";
import { RealMessages } from "./pages/RealMessages";
import { messagingApi } from "./lib/messaging";
import { ImporterClearance } from "./pages/ImporterClearance";
import { ImporterOrders } from "./pages/ImporterOrders";
import { ImportRequests } from "./pages/ImportRequests";
import { Notifications } from "./pages/Notifications";
import { Orders } from "./pages/Orders";
import { Overview } from "./pages/Overview";
import { photoStorageKey, ProfileSettings } from "./pages/ProfileSettings";
import { Shipments } from "./pages/Shipments";
import type { Page } from "./types";

// Keys the earlier prototype wrote to localStorage. Account data now comes from the server.
const LEGACY_KEYS = ["tradexa-user-name", "tradexa-user-email", "tradexa-role", "tradexa-user-phone", "tradexa-company-name", "tradexa-user-photo"];

function displayName(me: Me) {
  return me.full_name || me.email.split("@")[0];
}

function readPhoto(userId: string) {
  try {
    return localStorage.getItem(photoStorageKey(userId)) || "";
  } catch {
    return "";
  }
}

export default function App() {
  const [me, setMe] = useState<Me | null>(null);
  const [restoring, setRestoring] = useState(true);
  const [photo, setPhoto] = useState("");
  const [page, setPage] = useState<Page>("Overview");
  const [menu, setMenu] = useState(false);
  // Shipment the Overview asked the Documents page to open; cleared on ordinary navigation.
  const [docShipment, setDocShipment] = useState<string | undefined>();
  const navigate = useCallback((next: Page) => { setDocShipment(undefined); setConversationId(undefined); setPage(next); }, []);
  const openDocuments = useCallback((shipmentId: string) => { setDocShipment(shipmentId); setPage("Documents"); }, []);
  const openClearance = useCallback((shipmentId: string) => { setDocShipment(shipmentId); setPage("Clearance"); }, []);
  // Opens a page, focused on a shipment where that page supports it (notifications and search).
  const openFor = useCallback((target: Page, shipmentId: string | null) => {
    setDocShipment(shipmentId && ["Documents", "Clearance", "Shipments"].includes(target) ? shipmentId : undefined);
    setPage(target);
  }, []);
  const openNotification = useCallback((n: { page: Page; shipment_id: string | null; target_type: string | null; target_id: string | null }) => {
    setConversationId(n.target_type === "conversation" && n.target_id ? n.target_id : undefined);
    setDocShipment(n.shipment_id && ["Documents", "Clearance", "Shipments"].includes(n.page) ? n.shipment_id : undefined);
    setPage(n.page);
  }, []);
  const [unread, setUnread] = useState<number | null>(null);
  const [unreadMessages, setUnreadMessages] = useState<number | null>(null);
  const [conversationId, setConversationId] = useState<string | undefined>();
  const refreshUnread = useCallback(() => {
    notificationsApi.unread().then((r) => setUnread(r.unread)).catch(() => undefined);
  }, []);
  const refreshMessages = useCallback(() => {
    messagingApi.unread().then((r) => setUnreadMessages(r.conversations)).catch(() => undefined);
  }, []);

  const signedIn = useCallback((user: Me) => {
    setMe(user);
    setPhoto(readPhoto(user.id));
  }, []);

  const signedOut = useCallback(() => {
    setMe(null);
    setPhoto("");
    setPage("Overview");
  }, []);

  useEffect(() => {
    try {
      LEGACY_KEYS.forEach((key) => localStorage.removeItem(key));
    } catch {
      // Storage may be unavailable (private mode); nothing to clean up then.
    }
    setSignedOutHandler(signedOut);
    const hasUrlToken = /[?&](reset_token|invite_token)=/.test(window.location.search);
    if (hasUrlToken) {
      setRestoring(false);
      return;
    }
    refreshSession().then((user) => {
      if (user) signedIn(user);
      setRestoring(false);
    });
  }, [signedIn, signedOut]);

  const signOut = async () => {
    try {
      await auth.logout();
    } finally {
      signedOut();
    }
  };

  const importerSignedIn = me?.role_label === "Importer";
  const messagesReal = importerSignedIn || me?.role_label === "C&F Agent";
  useEffect(() => {
    if (!importerSignedIn) { setUnread(null); return; }
    refreshUnread();
    const timer = window.setInterval(refreshUnread, 60000);
    return () => window.clearInterval(timer);
  }, [importerSignedIn, page, refreshUnread]);
  useEffect(() => {
    if (!messagesReal) { setUnreadMessages(null); return; }
    refreshMessages();
    const timer = window.setInterval(refreshMessages, 60000);
    return () => window.clearInterval(timer);
  }, [messagesReal, page, refreshMessages]);

  if (restoring) return <div className="app-loading" role="status">Loading your workspace...</div>;
  if (!me) return <AuthPage onSignedIn={signedIn}/>;

  const role = me.role_label;
  const userName = displayName(me);
  return <div className="app-shell">
    <Sidebar role={role} page={page} setPage={navigate} open={menu} close={() => setMenu(false)} unread={unread} unreadMessages={unreadMessages}/>
    {menu && <div className="mobile-overlay" onClick={() => setMenu(false)}/>}
    <div className="main-shell"><Header role={role} userName={userName} photo={photo} onMenu={() => setMenu(true)} onOpenSettings={() => setPage("Settings")} onSignOut={() => { void signOut(); }} unread={unread} onOpenNotifications={() => navigate("Notifications")} onOpenMessages={() => navigate("Messages")} unreadMessages={unreadMessages} onOpenResult={(r) => openFor(r.page, r.shipment_id)}/><main>
      {page === "Overview" && <Overview role={role} userName={userName} go={navigate} openDocuments={openDocuments} openClearance={openClearance}/>}
      {page === "Marketplace" && <Marketplace role={role} go={navigate}/>}
      {page === "Agents" && <Agents role={role} go={navigate}/>}
      {page === "Documents" && <Documents key={docShipment || "default"} go={navigate} initialShipmentId={docShipment}/>}
      {page === "Shipments" && <Shipments key={docShipment || "default"} initialShipmentId={docShipment}/>}
      {page === "Clearance" && (role === "Importer" ? <ImporterClearance key={docShipment || "default"} go={navigate} initialShipmentId={docShipment}/> : <Clearance/>)}
      {page === "Messages" && (messagesReal ? <RealMessages key={conversationId || "default"} importer={role === "Importer"} initialConversationId={conversationId} openDocuments={openDocuments} onChanged={() => { refreshMessages(); refreshUnread(); }}/> : <Messages/>)}
      {page === "Compliance" && <Compliance/>}
      {page === "Orders" && (role === "Importer" ? <ImporterOrders go={navigate}/> : <Orders role={role}/>)}
      {page === "Requests" && <ImportRequests go={navigate}/>}
      {page === "Notifications" && <Notifications open={openNotification} onChanged={refreshUnread}/>}
      {page === "Settings" && <ProfileSettings me={me} photo={photo} onSaved={setMe} onPhotoChange={setPhoto}/>}
    </main></div>
  </div>;
}
