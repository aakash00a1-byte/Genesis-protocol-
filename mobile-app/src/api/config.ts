// Genesis Protocol API Configuration
// Production backend is the Hugging Face Space; it is the only live host.
export const API_CONFIG = {
  BASE_URL: 'https://genesisno-genesis-automaton.hf.space',
  API_VERSION: '',  // Backend uses /api/ prefix directly
  TIMEOUT: 30000,
  RETRY_ATTEMPTS: 3,
};

export const getFullApiUrl = (endpoint: string): string => {
  return `${API_CONFIG.BASE_URL}/api/${endpoint}`;
};