import React, { useCallback, useEffect, useState } from "react";
import { ActivityIndicator, Pressable, SafeAreaView, StyleSheet, Text, View } from "react-native";
import { StatusBar } from "expo-status-bar";
import Constants from "expo-constants";
import SettingsScreen from "./src/screens/SettingsScreen";
import CaptureScreen from "./src/screens/CaptureScreen";
import ResultScreen from "./src/screens/ResultScreen";
import ChangePasswordScreen from "./src/screens/ChangePasswordScreen";
import HistoryScreen from "./src/screens/HistoryScreen";
import { colors } from "./src/components/ui";
import { KEYS, getItem, removeItem, setItem } from "./src/lib/storage";
import { me } from "./src/lib/api";
import type { HistoryItem, RecognizeResult, User } from "./src/lib/types";

type Tab = "capture" | "history" | "settings";

const DEFAULT_URL: string =
  process.env.EXPO_PUBLIC_API_BASE_URL ?? (Constants.expoConfig?.extra?.defaultApiBaseUrl as string | undefined) ?? "";

export default function App() {
  const [booting, setBooting] = useState(true);
  const [baseUrl, setBaseUrl] = useState(DEFAULT_URL);
  const [token, setToken] = useState<string | null>(null);
  const [user, setUser] = useState<User | null>(null);
  const [tab, setTab] = useState<Tab>("settings");
  const [history, setHistory] = useState<HistoryItem[]>([]);
  const [current, setCurrent] = useState<(HistoryItem & { photoUri?: string }) | null>(null);

  // Restore session from secure storage and validate the token.
  useEffect(() => {
    (async () => {
      try {
        const [t, u] = await Promise.all([getItem(KEYS.token), getItem(KEYS.baseUrl)]);
        if (u) setBaseUrl(u);
        if (t && u) {
          const profile = await me(u, t);
          setToken(t);
          setUser(profile);
          setTab("capture");
        }
      } catch {
        await removeItem(KEYS.token);
      } finally {
        setBooting(false);
      }
    })();
  }, []);

  const onLoggedIn = async (base: string, t: string, u: User) => {
    await Promise.all([setItem(KEYS.token, t), setItem(KEYS.baseUrl, base)]);
    setBaseUrl(base);
    setToken(t);
    setUser(u);
    setTab("capture");
  };

  const logout = useCallback(async () => {
    await removeItem(KEYS.token);
    setToken(null);
    setUser(null);
    setCurrent(null);
    setHistory([]);
    setTab("settings");
  }, []);

  const onResult = (result: RecognizeResult, placeLabel: string, photoUri: string) => {
    const item = { result, placeLabel, at: new Date().toISOString(), photoUri };
    setHistory((h) => [item, ...h].slice(0, 50));
    setCurrent(item);
  };

  if (booting) {
    return (
      <View style={[st.root, { alignItems: "center", justifyContent: "center" }]}>
        <ActivityIndicator />
      </View>
    );
  }

  const authed = !!token && !!user;

  let body: React.ReactNode;
  if (authed && user?.must_change_password) {
    body = (
      <ChangePasswordScreen
        baseUrl={baseUrl}
        token={token}
        onDone={() => setUser({ ...user, must_change_password: false })}
        onAuthError={logout}
      />
    );
  } else if (!authed || tab === "settings") {
    body = <SettingsScreen baseUrl={baseUrl} user={user} onLoggedIn={onLoggedIn} onLogout={logout} />;
  } else if (current) {
    body = (
      <ResultScreen
        result={current.result}
        placeLabel={current.placeLabel}
        photoUri={current.photoUri}
        baseUrl={baseUrl}
        token={token}
        onAgain={() => setCurrent(null)}
      />
    );
  } else if (tab === "history") {
    body = <HistoryScreen items={history} onOpen={(i) => setCurrent(i)} />;
  } else {
    body = <CaptureScreen baseUrl={baseUrl} token={token} onResult={onResult} onAuthError={logout} />;
  }

  return (
    <SafeAreaView style={st.root}>
      <StatusBar style="dark" />
      <View style={{ flex: 1 }}>{body}</View>
      {authed ? (
        <View style={st.tabs}>
          {(["capture", "history", "settings"] as Tab[]).map((t) => (
            <Pressable
              key={t}
              style={st.tab}
              onPress={() => {
                setCurrent(null);
                setTab(t);
              }}
            >
              <Text style={[st.tabText, tab === t && st.tabOn]}>{t === "capture" ? "Capture" : t === "history" ? "Recent" : "Settings"}</Text>
            </Pressable>
          ))}
        </View>
      ) : null}
    </SafeAreaView>
  );
}

const st = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.bg },
  tabs: { flexDirection: "row", borderTopWidth: 1, borderTopColor: colors.border, backgroundColor: "#fff" },
  tab: { flex: 1, padding: 14, alignItems: "center" },
  tabText: { color: colors.muted, fontWeight: "600" },
  tabOn: { color: colors.primary },
});
