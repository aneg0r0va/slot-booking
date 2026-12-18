import http from 'k6/http';
import { check } from 'k6';
import { Rate } from 'k6/metrics';

const base = __ENV.BASE_URL || 'http://127.0.0.1:18080';
const cacheHits = new Rate('booking_cache_hits');

export const options = {
  scenarios: {
    read: {
      executor: 'constant-arrival-rate',
      rate: 50,
      timeUnit: '1s',
      duration: '30s',
      preAllocatedVUs: 20,
      maxVUs: 20,
    },
  },
  thresholds: {
    'http_req_duration{scenario:read}': ['p(95)<300'],
    'http_req_failed{scenario:read}': ['rate<0.01'],
    'checks{scenario:read}': ['rate>0.99'],
    dropped_iterations: ['count==0'],
  },
};

export function setup() {
  const slot = new Date();
  slot.setUTCMinutes(0, 0, 0);
  slot.setUTCHours(slot.getUTCHours() + 1);
  const response = http.post(`${base}/bookings`, JSON.stringify({
    resource_id: `hw6-${Date.now()}-${Math.random().toString(36).slice(2)}`,
    user_id: 'hw6-load-test',
    slot_start: slot.toISOString(),
  }), { headers: { 'Content-Type': 'application/json' } });

  if (response.status !== 201) {
    throw new Error(`Не удалось создать тестовую бронь: HTTP ${response.status} ${response.body}`);
  }
  const id = response.json('id');
  http.get(`${base}/bookings/${id}`);
  console.log(`ID тестовой брони: ${id}`);
  return { id };
}

export default function ({ id }) {
  const response = http.get(`${base}/bookings/${id}`, { tags: { name: 'GET /bookings/:id' } });
  check(response, { 'бронь прочитана': (r) => r.status === 200 && r.json('id') === id });
  cacheHits.add(response.headers['X-Cache'] === 'HIT');
}

export function teardown({ id }) {
  const response = http.del(`${base}/bookings/${id}`);
  if (response.status !== 200) {
    console.warn(`Не удалось отменить тестовую бронь ${id}: HTTP ${response.status}`);
  }
}
