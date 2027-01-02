# Outer sandbox settings

These optional settings limit what the terminal commands of a coding agent can reach. They work together with the inner sandbox of ADK Box.

## VS Code GitHub Copilot (User `settings.json` — do not commit absolute user paths)

**macOS User `settings.json`:**
```json
{
  "chat.agent.sandbox.enabled": "on",
  "chat.agent.sandbox.allowUnsandboxedCommands": false,
  "chat.agent.sandbox.network.allowNetwork": true,
  "chat.agent.sandbox.network.allowedDomains": [
    "generativelanguage.googleapis.com"
  ],
  "chat.agent.sandbox.fileSystem.userConfiguredPaths": {
    "readwritePaths": [],
    "readonlyPaths": [],
    "deniedPaths": [
      "/Users/<your-user>/.ssh",
      "/Users/<your-user>/.aws",
      "/Users/<your-user>/.config/gcloud"
    ]
  }
}
```

This sandbox can block folders outside the workspace. When you set `ADKBOX_EXTRA_MOUNTS`, add the same folders to `readonlyPaths`, on macOS and on Windows. If a folder stays blocked, the runner stops with `[Mount Error]`. Do the same with the folder in `ADKBOX_APPS_DIR`: if it stays blocked, the runner stops with `[Configuration Error]`. In Copilot, `/sandbox policy` shows which paths the session can reach.

`allowedDomains` lists only the Gemini API. When an own app uses another provider, add its host name, on macOS and on Windows. For Azure OpenAI, this is the host name in `AZURE_OPENAI_ENDPOINT`, for example `your-resource.openai.azure.com`.

When another project is open, this sandbox can block the log file `adkbox.log` in the folder of ADK Box. The run then prints `[Log Failed]`, and its result is valid.

On macOS, this sandbox blocks the certificate service of the system. Gemini calls then fail with `OSStatus -26276`. Set `SSL_CERT_FILE=/etc/ssl/cert.pem` in `.env`.

**Windows 11 User `settings.json`:** *(Note: full terminal sandbox parity is supported in WSL2; native Windows host terminal sandboxing is experimental)*
```json
{
  "chat.agent.sandbox.enabled": "on",
  "chat.agent.sandbox.allowUnsandboxedCommands": false,
  "chat.agent.sandbox.network.allowNetwork": true,
  "chat.agent.sandbox.network.allowedDomains": [
    "generativelanguage.googleapis.com"
  ],
  "chat.agent.sandbox.fileSystem.userConfiguredPaths": {
    "readwritePaths": [],
    "readonlyPaths": [],
    "deniedPaths": [
      "C:\\Users\\<your-user>\\.ssh",
      "C:\\Users\\<your-user>\\.aws",
      "C:\\Users\\<your-user>\\AppData\\Roaming\\gcloud"
    ]
  }
}
```

**Optional Hardened Secret-Masking Mode (VS Code Copilot):** If you store `GOOGLE_API_KEY` in your host shell environment instead of `./.env` on disk, add the following to VS Code `settings.json` so outer-sandboxed processes only receive a placeholder token and VS Code's proxy injects the real key exclusively on HTTPS requests to `generativelanguage.googleapis.com`:
```json
{
  "chat.agent.sandbox.credentials.envVars": {
    "GOOGLE_API_KEY": {
      "injectHosts": [
        "generativelanguage.googleapis.com"
      ]
    }
  }
}
```

## Antigravity CLI (`~/.gemini/antigravity-cli/settings.json`)

The [sandbox of Antigravity CLI](https://antigravity.google/docs/sandbox/) is off, unless you set `enableTerminalSandbox` or use `auto` mode. It blocks `.env` files and the network. The runner needs both, so allow the runner command to run outside this sandbox when the CLI asks. This text follows Google's documentation: ADK Box was not tested with Antigravity CLI yet.

## Gemini CLI Outer Sandbox (`~/.gemini/settings.json` or `.gemini/settings.json`)

Enable Gemini CLI's built-in execution sandbox (Seatbelt `sandbox-exec` on macOS; low-integrity sandbox on Windows) alongside `.geminiignore`:
```json
{
  "context": {
    "fileName": [
      "GEMINI.md",
      "AGENTS.md"
    ],
    "fileFiltering": {
      "respectGeminiIgnore": true
    }
  },
  "tools": {
    "sandbox": true,
    "sandboxNetworkAccess": true
  }
}
```
