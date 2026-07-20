"use client";

import { useRouter } from "next/navigation";

import { useAuth } from "@/lib/auth-context";

export default function DashboardPage() {
  const router = useRouter();
  const { user, logout } = useAuth();

  function handleLogout() {
    logout();
    router.replace("/login");
  }

  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-6 p-8">
      <div className="text-center">
        <h1 className="text-3xl font-semibold">
          Welcome, {user?.email}
        </h1>
        <p className="mt-2 text-sm text-gray-500">
          Your role: <span className="font-medium">{user?.role}</span>
        </p>
      </div>

      <button
        onClick={handleLogout}
        className="rounded-lg border border-gray-300 bg-white px-4 py-2 text-sm font-medium transition hover:bg-gray-100"
      >
        Log out
      </button>
    </main>
  );
}
