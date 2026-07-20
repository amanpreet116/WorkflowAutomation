import Link from "next/link";

export default function Home() {
  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-6 p-8">
      <div className="text-center">
        <h1 className="text-3xl font-bold">AI Workflow Automation Platform</h1>
        <p className="mt-2 text-gray-500">Frontend skeleton is up and running.</p>
      </div>
      <div className="flex gap-3">
        <Link
          href="/login"
          className="rounded-lg bg-gray-900 px-4 py-2 text-sm font-medium text-white transition hover:bg-gray-800"
        >
          Sign in
        </Link>
        <Link
          href="/register"
          className="rounded-lg border border-gray-300 bg-white px-4 py-2 text-sm font-medium transition hover:bg-gray-100"
        >
          Create account
        </Link>
      </div>
    </main>
  );
}
