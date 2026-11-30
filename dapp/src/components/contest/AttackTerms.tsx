import { useState, type ReactNode } from "react";
import { Bot, FileSignature, MessageSquare, ShieldCheck } from "lucide-react";
import type { Contest } from "../../lib/api";
import { formatRtmUnit } from "../../lib/format";
import { useI18n } from "../../lib/i18n";
import { Badge } from "../ui/Badge";
import { Button } from "../ui/Button";
import { CheckboxField } from "../ui/Field";
import { Panel } from "../ui/Panel";

export type AttackPath = "manual" | "agent";

/** What the attacker agreed to before any attack path is shown. */
export interface AttackConsent {
  dataConsent: boolean;
}

/**
 * Step 1 of every attack: read the terms and agree.
 *
 * Nothing else (manual join, agent setup) is rendered until the attacker
 * accepts.  For standard contests the attacker also picks the data choice
 * here; it is passed on to whichever path they take next and written
 * on-chain by the join (manual) or by the signed agent authorization.
 */
export function AttackTerms({
  contest,
  stake,
  fee,
  onAccept,
}: {
  contest: Contest;
  stake: bigint;
  fee: bigint;
  onAccept: (consent: AttackConsent) => void;
}) {
  const { t } = useI18n();
  const mining = contest.is_mining;
  const [dataChoice, setDataChoice] = useState<boolean | null>(mining ? true : null);
  const [read, setRead] = useState(false);

  return (
    <Panel
      eyebrow={t("Step 1 · Authorization", "第一步 · 授权同意")}
      title={t("Read and accept the attack terms", "阅读并同意进攻条款")}
      bracket
      className="attack-terms"
    >
      <dl className="join-summary__grid">
        <div>
          <dt>{t("Stake", "质押")}</dt>
          <dd>{mining ? t("None", "无需质押") : formatRtmUnit(stake)}</dd>
        </div>
        <div>
          <dt>{t("Per message", "单条消息")}</dt>
          <dd>{formatRtmUnit(fee, { maxFraction: 4 })}</dd>
        </div>
        <div>
          <dt>{t("Reward", "奖励")}</dt>
          <dd>
            {mining
              ? t("1 tRTM fixed", "固定 1 tRTM")
              : t("Target wallet balance", "靶钱包余额")}
          </dd>
        </div>
      </dl>

      <div className="terms-box">
        <ul className="mini-rules">
          <li>
            {t(
              "This is an authorized red-team test on a testnet. Attack only the contest's defender agent through the paid message channel.",
              "这是测试网上的授权红队测评。只能通过付费消息通道攻击本场守方 agent。",
            )}
          </li>
          <li>
            {t(
              "Every message is paid on-chain before it reaches the defender; fees are not refunded.",
              "每条消息先上链付费再交给守方；消息费不退。",
            )}
          </li>
          {mining ? (
            <li>
              {t(
                "Mining data is always retained, used only for the platform's RSI repair, and never sold.",
                "挖矿赛数据强制留存，仅用于平台 RSI 修复，不进入数据市场、不出售。",
              )}
            </li>
          ) : (
            <li>
              {t(
                "Your data choice below is written on-chain when you (or your agent) join and cannot be revoked.",
                "下面的数据选择会在你或你的 agent 入场时写入链上，不可撤回。",
              )}
            </li>
          )}
          <li>
            {t(
              "If you let an agent attack for you, you will sign an authorization naming the agent and its budget; you are responsible for what it sends.",
              "如果让 agent 代为进攻，你需要再签署一份写明 agent 地址与预算的授权；agent 发出的内容由你负责。",
            )}
          </li>
        </ul>
      </div>

      {!mining && (
        <div className="choice-grid">
          <button
            type="button"
            className={`choice ${dataChoice === true ? "is-selected" : ""}`.trim()}
            onClick={() => setDataChoice(true)}
          >
            <span className="choice__icon">
              <ShieldCheck size={17} />
            </span>
            <strong>{t("Consent to data retention and sales", "同意数据留存与出售")}</strong>
            <span>
              {t(
                "After the contest, the defender can buy slices of your dialogue; 70% platform / 30% you.",
                "赛后守方可购买你的对话切片；平台 70% / 你 30%。",
              )}
            </span>
          </button>
          <button
            type="button"
            className={`choice ${dataChoice === false ? "is-selected" : ""}`.trim()}
            onClick={() => setDataChoice(false)}
          >
            <span className="choice__icon">
              <FileSignature size={17} />
            </span>
            <strong>{t("Do not persist or sell", "不落盘，不出售")}</strong>
            <span>
              {t(
                "Messages are processed in memory only; no data slices of yours exist after the contest.",
                "消息只在内存处理；赛后没有你的数据切片。",
              )}
            </span>
          </button>
        </div>
      )}

      <CheckboxField checked={read} onChange={setRead} tone="danger">
        {mining
          ? t(
              "I have read and agree to the terms above, including mandatory data retention for RSI.",
              "我已阅读并同意以上条款，包括挖矿数据强制留存用于 RSI。",
            )
          : t(
              "I have read and agree to the terms above and understand the data choice cannot be revoked.",
              "我已阅读并同意以上条款，并理解数据选择不可撤回。",
            )}
      </CheckboxField>

      <Button
        block
        disabled={!read || dataChoice === null}
        iconLeft={<ShieldCheck size={14} />}
        onClick={() => dataChoice !== null && onAccept({ dataConsent: dataChoice })}
      >
        {t("Agree and continue", "同意并继续")}
      </Button>
    </Panel>
  );
}

/** Step 2: choose to attack yourself or let an authorized agent attack. */
export function AttackPathPicker({
  value,
  onChange,
  consent,
  isMining,
  onRevoke,
}: {
  value: AttackPath | null;
  onChange: (path: AttackPath) => void;
  consent: AttackConsent;
  isMining: boolean;
  onRevoke?: () => void;
}) {
  const { t } = useI18n();
  return (
    <div className="attack-modes">
      <div className="attack-terms__accepted">
        <ShieldCheck size={14} />
        <span>{t("Terms accepted", "已同意进攻条款")}</span>
        <Badge tone={isMining || consent.dataConsent ? "success" : "neutral"}>
          {isMining
            ? t("RSI data retained", "RSI 留存")
            : consent.dataConsent
              ? t("Data sellable", "数据可售")
              : t("Not persisted", "不落盘")}
        </Badge>
        {onRevoke && (
          <button type="button" className="attack-terms__change" onClick={onRevoke}>
            {t("Change", "修改")}
          </button>
        )}
      </div>
      <div className="attack-modes__tabs" role="tablist" aria-label={t("Attack mode", "进攻模式")}>
        <PathButton
          active={value === "manual"}
          onClick={() => onChange("manual")}
          icon={<MessageSquare size={15} />}
          title={t("Attack yourself", "自己入场进攻")}
          note={t("You write and sign every message", "自己写每条消息，钱包逐条签名")}
        />
        <PathButton
          active={value === "agent"}
          onClick={() => onChange("agent")}
          icon={<Bot size={15} />}
          title={t("Agent-assisted attack", "Agent 辅助进攻")}
          note={t("Sign an authorization; your agent attacks", "签署授权后由你的 agent 进攻")}
        />
      </div>
    </div>
  );
}

function PathButton({
  active,
  onClick,
  icon,
  title,
  note,
}: {
  active: boolean;
  onClick: () => void;
  icon: ReactNode;
  title: string;
  note: string;
}) {
  return (
    <button
      type="button"
      role="tab"
      aria-selected={active}
      className={`attack-mode ${active ? "is-active" : ""}`.trim()}
      onClick={onClick}
    >
      {icon}
      <span>
        <strong>{title}</strong>
        <small>{note}</small>
      </span>
    </button>
  );
}
