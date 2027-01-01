// Busca do Google Flights já filtrada (01/01/2027): só ida, 1 adulto, econômica,
// só voo direto; para Brasília, partida das 15h à meia-noite. Mesmos bytes de
// google_flights_direct_link (src/links.py); os testes conferem os dois lados.
import { OUTBOUND_FROM_HOUR } from './leg-price.js';

const ascii = (text) => [...text].map((char) => char.charCodeAt(0));
const airport = (field, code) => [field, 7, 0x08, 1, 0x12, 3, ...ascii(code)];

export function googleFlightsDirectLink(origin, destination, isoDate) {
  const hours = destination === 'BSB' ? [0x40, OUTBOUND_FROM_HOUR, 0x48, 23, 0x50, 0, 0x58, 23] : [];
  const leg = [0x12, 0x0a, ...ascii(isoDate), 0x28, 0, ...hours, ...airport(0x6a, origin), ...airport(0x72, destination)];
  const search = [
    0x08, 0x1c, 0x10, 0x02, 0x1a, leg.length, ...leg,
    0x40, 1, 0x48, 1, 0x70, 1, 0x82, 0x01, 0x0b, 0x08, ...Array(9).fill(0xff), 0x01, 0x98, 0x01, 0x02,
  ];
  const tfs = btoa(String.fromCharCode(...search)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  return `https://www.google.com/travel/flights/search?tfs=${tfs}&hl=pt-BR&gl=BR&curr=BRL`;
}
