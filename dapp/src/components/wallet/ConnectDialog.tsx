import { useEffect, useMemo, useState, type ReactNode } from "react";
import { ArrowUpRight, QrCode, Wallet } from "lucide-react";
import { useConnect, type Connector } from "wagmi";
import { useI18n } from "../../lib/i18n";
import { BROWSER_WALLET_ID } from "../../lib/chain";
import { Dialog } from "../ui/Dialog";
import { Button } from "../ui/Button";
import { Alert } from "../ui/Alert";
import { errorText } from "../../lib/format";
import { useToast } from "../../context/ToastContext";

/**
 * Mainstream wallets. Installed extensions announce themselves through
 * EIP-6963 (matched here by rdns); the rest are offered as install links.
 */
const KNOWN_WALLETS: Array<{ name: string; rdns: string[]; url: string }> = [
  { name: "MetaMask", rdns: ["io.metamask", "io.metamask.flask"], url: "https://metamask.io/download/" },
  { name: "OKX Wallet", rdns: ["com.okex.wallet"], url: "https://www.okx.com/web3" },
  { name: "Binance Wallet", rdns: ["com.binance.wallet"], url: "https://www.binance.com/web3wallet" },
  { name: "Rabby Wallet", rdns: ["io.rabby"], url: "https://rabby.io/" },
  { name: "Coinbase Wallet", rdns: ["com.coinbase.wallet"], url: "https://www.coinbase.com/wallet/downloads" },
  { name: "Bitget Wallet", rdns: ["com.bitget.web3"], url: "https://web3.bitget.com/" },
  { name: "Trust Wallet", rdns: ["com.trustwallet.app"], url: "https://trustwallet.com/browser-extension" },
  { name: "TokenPocket", rdns: ["pro.tokenpocket"], url: "https://www.tokenpocket.pro/" },
  { name: "Phantom", rdns: ["app.phantom"], url: "https://phantom.com/download" },
  { name: "Zerion", rdns: ["io.zerion.wallet"], url: "https://zerion.io/extension" },
];

function hasLegacyProvider(): boolean {
  return (
    typeof window !== "undefined" &&
    Boolean((window as unknown as { ethereum?: unknown }).ethereum)
  );
}

function rdnsOf(connector: Connector): string[] {
  // EIP-6963 connectors use the wallet's rdns as their id (wagmi's
  // providerDetailToConnector); some versions also expose `rdns`.
  const value = (connector as Connector & { rdns?: string | readonly string[] }).rdns;
  const list = !value ? [] : typeof value === "string" ? [value] : [...value];
  return [...list, connector.id];
}

export function ConnectDialog({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const { connectors, connectAsync, isPending } = useConnect();
  const { t } = useI18n();
  const { toast } = useToast();
  const [error, setError] = useState("");
  const [pendingId, setPendingId] = useState<string | null>(null);
  const [legacy, setLegacy] = useState(hasLegacyProvider);

  // Some wallets inject a moment after load; re-check whenever it opens.
  useEffect(() => {
    if (open) setLegacy(hasLegacyProvider());
  }, [open]);

  const { installed, walletConnect, missing } = useMemo(() => {
    const announced = connectors.filter(
      (connector) => connector.type === "injected" && connector.id !== BROWSER_WALLET_ID,
    );
    const list: Connector[] = [...announced];
    // The window.ethereum fallback is only useful for wallets that do not
    // announce through EIP-6963 (mostly mobile in-app browsers).
    const fallback = connectors.find((connector) => connector.id === BROWSER_WALLET_ID);
    if (fallback && legacy && announced.length === 0) list.push(fallback);
    const seen = new Set(announced.flatMap(rdnsOf));
    const names = new Set(list.map((connector) => connector.name.toLowerCase()));
    return {
      installed: list,
      walletConnect: connectors.find((connector) => connector.type === "walletConnect"),
      missing: KNOWN_WALLETS.filter(
        (wallet) =>
          !wallet.rdns.some((rdns) => seen.has(rdns)) && !names.has(wallet.name.toLowerCase()),
      ),
    };
  }, [connectors, legacy]);

  async function connect(connector: Connector) {
    setError("");
    setPendingId(connector.uid);
    const isWalletConnect = connector.type === "walletConnect";
    // The WalletConnect QR modal is its own overlay; close ours first so the
    // two dialogs do not fight over focus and stacking.
    if (isWalletConnect) onClose();
    try {
      await connectAsync({ connector });
      onClose();
    } catch (reason) {
      const message = errorText(reason);
      if (isWalletConnect) {
        if (!/reset|rejected|closed|cancel/i.test(message)) {
          toast({
            title: t("Mobile wallet connection failed", "手机钱包连接失败"),
            description: message,
            tone: "error",
          });
        }
        return;
      }
      setError(
        /provider not found/i.test(message)
          ? t(
              `${connector.name} is not available in this browser. Unlock or enable the extension and refresh the page.`,
              `当前浏览器里找不到 ${connector.name}。请解锁或启用该钱包扩展后刷新页面。`,
            )
          : message,
      );
    } finally {
      setPendingId(null);
    }
  }

  function option(connector: Connector, note: string, icon?: ReactNode) {
    return (
      <button
        key={connector.uid}
        type="button"
        className="connect-option"
        onClick={() => void connect(connector)}
        disabled={isPending}
      >
        <span className="connect-option__icon">
          {connector.icon ? (
            <img src={connector.icon} alt="" width={22} height={22} />
          ) : (
            icon ?? <Wallet size={19} />
          )}
        </span>
        <span className="connect-option__text">
          <strong>{connector.name}</strong>
          <span>{note}</span>
        </span>
        <span className="connect-option__action">
          {pendingId === connector.uid ? t("Connecting…", "连接中…") : t("Connect", "连接")}
        </span>
      </button>
    );
  }

  return (
    <Dialog
      open={open}
      onClose={onClose}
      eyebrow={t("Access control / wallet", "访问控制 / 钱包")}
      title={t("Connect your operator wallet", "连接你的操作钱包")}
      description={t(
        "Use a wallet to sign transactions. The platform never sees your private key and never signs on your behalf.",
        "使用钱包签名交易。平台不会接触你的私钥，也不会代你签名。",
      )}
      size="sm"
    >
      <div className="connect-list">
        {installed.length > 0 && (
          <p className="connect-section">{t("Detected in this browser", "已检测到的钱包")}</p>
        )}
        {installed.map((connector) => option(connector, t("Installed", "已安装")))}

        {walletConnect &&
          option(
            walletConnect,
            t("Scan with a mobile wallet (OKX, Binance, Trust, imToken…)", "手机钱包扫码（OKX、币安、Trust、imToken 等）"),
            <QrCode size={19} />,
          )}

        {installed.length === 0 && !walletConnect && (
          <div className="connect-empty">
            <p>{t("No wallet extension was detected.", "没有检测到钱包扩展。")}</p>
            <p className="muted small">
              {t(
                "Install any wallet below, refresh the page and try again. On mobile, open this page in the wallet app's browser.",
                "安装下面任意一个钱包后刷新页面重试；手机上请在钱包 App 的内置浏览器里打开本页。",
              )}
            </p>
          </div>
        )}

        {missing.length > 0 && (
          <>
            <p className="connect-section">{t("Other wallets", "其他钱包（未安装）")}</p>
            <div className="connect-links">
              {missing.map((wallet) => (
                <a
                  key={wallet.name}
                  href={wallet.url}
                  target="_blank"
                  rel="noreferrer"
                  className="connect-link"
                >
                  {wallet.name}
                  <ArrowUpRight size={12} />
                </a>
              ))}
            </div>
          </>
        )}
      </div>

      {error && (
        <Alert tone="error" title={t("Connection failed", "连接失败")}>
          {error}
        </Alert>
      )}

      <p className="dialog__note">
        {t(
          "Any EIP-6963 wallet extension appears automatically. Testnet assets have no value.",
          "支持 EIP-6963 的钱包扩展会自动出现在列表里。测试网资产无价值。",
        )}
      </p>
      <div className="dialog__inline-actions">
        <Button variant="ghost" onClick={onClose}>
          {t("Maybe later", "稍后再说")}
        </Button>
      </div>
    </Dialog>
  );
}
