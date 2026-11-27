import { useState } from 'react';
import { api, post, useResource } from '../resumes/model';
import { ActionButton, Feedback } from '../ui/controls';

const deviceKey = 'foundary-vacancy-push';

function publicKey(value: string) {
  const standard = value.replace(/-/g, '+').replace(/_/g, '/');
  return Uint8Array.from(atob(standard), character => character.charCodeAt(0));
}

export function VacancyPush() {
  const configuration = useResource<{ public_key: string | null }>('/api/vacancy-push', 0);
  const [device, setDevice] = useState(() => localStorage.getItem(deviceKey) ?? '');
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const supported = window.isSecureContext && 'serviceWorker' in navigator
    && 'PushManager' in window && 'Notification' in window;

  async function run(action: 'enable' | 'disable' | 'test') {
    setPending(true); setError(''); setMessage('');
    try {
      if (action === 'test') {
        await post('/api/vacancy-push/devices/' + device + '/test', {});
        setMessage('Push-служба приняла уведомление. Проверьте уведомления на устройстве.');
      } else if (action === 'disable') {
        await api('/api/vacancy-push/devices/' + device, { method: 'DELETE' });
        localStorage.removeItem(deviceKey);
        setDevice('');
        const registration = await navigator.serviceWorker.getRegistration();
        await (await registration?.pushManager.getSubscription())?.unsubscribe();
      } else {
        const key = configuration.value?.public_key;
        if (!key) return;
        if (await Notification.requestPermission() !== 'granted') {
          throw new Error('Разрешите уведомления для Foundary в настройках устройства.');
        }
        await navigator.serviceWorker.register('/vacancy-push.js');
        const registration = await navigator.serviceWorker.ready;
        const existing = await registration.pushManager.getSubscription();
        const expected = publicKey(key);
        const actual = existing?.options.applicationServerKey;
        const same = actual && new Uint8Array(actual).every((byte, index) => byte === expected[index]);
        if (existing && !same) await existing.unsubscribe();
        const subscription = existing && same ? existing : await registration.pushManager.subscribe({
          userVisibleOnly: true, applicationServerKey: expected,
        });
        const result = await post<{ id: string }>('/api/vacancy-push/devices', subscription.toJSON());
        localStorage.setItem(deviceKey, result.id);
        setDevice(result.id);
      }
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Не удалось изменить уведомления.');
    } finally { setPending(false); }
  }

  return <section className="cover-letter-section" aria-labelledby="push-heading">
    <h2 id="push-heading">Уведомления на этом устройстве</h2>
    {!supported && <Feedback>Откройте Foundary по HTTPS в поддерживаемом браузере. На iPhone добавьте сайт на экран «Домой» и откройте его оттуда.</Feedback>}
    {supported && configuration.value && !configuration.value.public_key && <Feedback>Web Push пока не настроен на сервере.</Feedback>}
    {configuration.error && <Feedback error>{configuration.error}</Feedback>}
    {supported && configuration.value?.public_key && <div className="cover-letter-actions">
      <ActionButton disabled={pending} onClick={() => void run('enable')}>{device ? 'Переподключить' : 'Включить уведомления'}</ActionButton>
      {device && <>
        <ActionButton disabled={pending} onClick={() => void run('test')}>Отправить тест</ActionButton>
        <ActionButton disabled={pending} onClick={() => void run('disable')}>Отключить</ActionButton>
      </>}
    </div>}
    {error && <Feedback error>{error}</Feedback>}
    {message && <Feedback>{message}</Feedback>}
  </section>;
}
