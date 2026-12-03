const vscode = require('vscode');
const fs = require('fs');
const path = require('path');

exports.activate = (context) => {
  const folders = (vscode.workspace.workspaceFolders || [])
    .map((f) => f.uri.fsPath)
    .filter((p) => p.includes('/.herdr/worktrees/'));
  if (folders.length === 0) return;
  const timer = setInterval(() => {
    const marker = folders.map((f) => path.join(f, '.greed-close')).find((m) => fs.existsSync(m));
    if (!marker && folders.every((f) => fs.existsSync(f))) return;
    clearInterval(timer);
    if (marker) fs.rmSync(marker, { force: true });
    vscode.commands.executeCommand('workbench.action.closeWindow');
  }, 1000);
  context.subscriptions.push({ dispose: () => clearInterval(timer) });
};
