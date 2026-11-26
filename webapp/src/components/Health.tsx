import type { HealthInfo } from '../types';

export default function Health({
  info,
  onRecheck,
}: {
  info: HealthInfo | null;
  onRecheck: () => void;
}) {
  const llm = info?.llm?.ok ?? false;
  const sr = info?.search?.ok ?? false;
  const db = info?.db?.ok ?? false;
  const vec = info?.db?.vector;
  const vecOk = vec?.ok ?? false;
  const vecDim = vec?.dim ?? 0;
  const vecCount = (vec?.stats?.memories ?? 0) + (vec?.stats?.hits ?? 0);
  const tip = info?.llm?.error || info?.db?.error || vec?.error || '';

  return (
    <>
      <div className="health" title={tip || `模型 ${llm ? '就绪' : '异常'} · 联网 ${sr ? '可用' : '不可用'} · PG ${db ? '就绪' : '异常'}`}>
        <span className={`dot ${llm ? 'ok' : 'bad'}`} />
        <span className="health-text">
          模型 {llm ? '就绪' : '异常'} · 联网 {sr ? '可用' : '不可用'}
        </span>
      </div>
      <div className="health" title={vec?.model ?? ''}>
        <span className={`dot ${db && vecOk ? 'ok' : 'bad'}`} />
        <span className="health-text">
          PG16 {db ? '就绪' : '异常'}
          {vecOk ? ` · 向量 ${vecDim}维/${vecCount}条` : ' · 向量关闭'}
        </span>
      </div>
      <button className="btn ghost tiny block" onClick={onRecheck}>
        重新检测
      </button>
    </>
  );
}
