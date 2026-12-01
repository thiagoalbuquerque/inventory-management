<template>
  <div class="restocking">
    <div class="page-header">
      <h2>{{ t('restocking.title') }}</h2>
      <p>{{ t('restocking.description') }}</p>
    </div>

    <div v-if="loading" class="loading">{{ t('common.loading') }}</div>
    <div v-else-if="error" class="error">{{ error }}</div>
    <div v-else>
      <div v-if="orderResult" class="success-banner" role="status">
        <span>
          {{ t('restocking.success', {
            number: orderResult.order_number,
            total: money(orderResult.total_cost),
            days: orderResult.lead_time_days
          }) }}
        </span>
        <router-link to="/orders" class="banner-link">{{ t('restocking.viewOrders') }}</router-link>
      </div>
      <div v-if="submitError" class="error submit-error" role="alert">{{ submitError }}</div>

      <div class="card budget-card">
        <div class="budget-top">
          <div>
            <div class="budget-label">{{ t('restocking.budget') }}</div>
            <div class="budget-readout">{{ money(budget) }}</div>
          </div>
          <button
            class="place-order-btn"
            :disabled="items.length === 0 || submitting"
            @click="placeOrder"
          >
            {{ submitting ? t('restocking.placing') : t('restocking.placeOrder') }}
          </button>
        </div>
        <input
          v-model.number="budget"
          class="budget-slider"
          type="range"
          min="0"
          :max="sliderMax"
          step="100"
          :style="{ '--fill': fillPercent + '%' }"
          :aria-label="t('restocking.budget')"
        />
        <div class="slider-scale">
          <span>{{ money(0) }}</span>
          <span class="slider-hint">{{ t('restocking.budgetHint') }}</span>
          <span>{{ money(sliderMax) }}</span>
        </div>
      </div>

      <div class="stats-grid">
        <div class="stat-card info">
          <div class="stat-label">{{ t('restocking.budgetSpent') }}</div>
          <div class="stat-value">{{ money(totalCost) }}</div>
        </div>
        <div class="stat-card success">
          <div class="stat-label">{{ t('restocking.remaining') }}</div>
          <div class="stat-value">{{ money(remainingBudget) }}</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">{{ t('restocking.itemsToOrder') }}</div>
          <div class="stat-value">{{ items.length }}</div>
        </div>
        <div class="stat-card warning">
          <div class="stat-label">{{ t('restocking.longestLeadTime') }}</div>
          <div class="stat-value">{{ t('restocking.days', { days: longestLeadTime }) }}</div>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <h3 class="card-title">{{ t('restocking.recommendedItems') }} ({{ items.length }})</h3>
        </div>
        <div v-if="items.length === 0" class="empty-state">{{ t('restocking.empty') }}</div>
        <div v-else class="table-container">
          <table>
            <thead>
              <tr>
                <th>{{ t('restocking.table.sku') }}</th>
                <th>{{ t('restocking.table.name') }}</th>
                <th>{{ t('restocking.table.trend') }}</th>
                <th>{{ t('restocking.table.quantity') }}</th>
                <th>{{ t('restocking.table.unitCost') }}</th>
                <th>{{ t('restocking.table.lineTotal') }}</th>
                <th>{{ t('restocking.table.leadTime') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in items" :key="item.sku">
                <td><strong>{{ item.sku }}</strong></td>
                <td>{{ translateProductName(item.name) }}</td>
                <td>
                  <span :class="['badge', item.trend]">{{ t(`trends.${item.trend}`) }}</span>
                </td>
                <td>{{ item.quantity }}</td>
                <td>{{ unitMoney(item.unit_cost) }}</td>
                <td><strong>{{ money(item.line_total) }}</strong></td>
                <td>{{ t('restocking.days', { days: item.lead_time_days }) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  </div>
</template>

<script>
import { ref, computed, watch, onMounted, onBeforeUnmount } from 'vue'
import { api } from '../api'
import { useI18n } from '../composables/useI18n'
import { formatCurrency, formatCurrencyWithDecimals } from '../utils/currency'

const STEP = 100
const DEBOUNCE_MS = 250

export default {
  name: 'Restocking',
  setup() {
    const { t, currentCurrency, translateProductName } = useI18n()

    const loading = ref(true)
    const error = ref(null)
    const budget = ref(0)
    const maxUsefulBudget = ref(0)
    const items = ref([])
    const totalCost = ref(0)
    const remainingBudget = ref(0)
    const submitting = ref(false)
    const submitError = ref(null)
    const orderResult = ref(null)

    const money = (amount) => formatCurrency(Number(amount) || 0, currentCurrency.value)
    // Unit costs are small (e.g. $8.25), so whole-dollar rounding would misstate them
    const unitMoney = (amount) => formatCurrencyWithDecimals(Number(amount) || 0, currentCurrency.value, 2)

    // Round up to the slider step so the max is reachable and the whole shortfall can be covered
    const sliderMax = computed(() => Math.max(STEP, Math.ceil(maxUsefulBudget.value / STEP) * STEP))
    const fillPercent = computed(() => Math.min(100, (budget.value / sliderMax.value) * 100))
    const longestLeadTime = computed(() =>
      items.value.reduce((max, item) => Math.max(max, item.lead_time_days), 0)
    )

    // Monotonic request counter: only the latest request may write state,
    // so a slow earlier response can't overwrite a newer one.
    let requestSeq = 0
    let debounceTimer = null

    const applyRecommendations = (data) => {
      items.value = data.items
      totalCost.value = data.total_cost
      remainingBudget.value = data.remaining_budget
      maxUsefulBudget.value = data.max_useful_budget
    }

    const fetchRecommendations = async () => {
      const seq = ++requestSeq
      try {
        const data = await api.getRestockRecommendations(budget.value)
        if (seq !== requestSeq) return
        applyRecommendations(data)
        error.value = null
      } catch (err) {
        if (seq !== requestSeq) return
        error.value = t('restocking.loadError') + ': ' + err.message
      }
    }

    // Initial load without a budget (defaults to 0) only to learn max_useful_budget for the slider
    const loadInitial = async () => {
      loading.value = true
      await fetchRecommendations()
      loading.value = false
    }

    watch(budget, () => {
      clearTimeout(debounceTimer)
      debounceTimer = setTimeout(fetchRecommendations, DEBOUNCE_MS)
    })

    const placeOrder = async () => {
      if (items.value.length === 0 || submitting.value) return
      // Cancel any pending debounced fetch so the order matches what is on screen
      clearTimeout(debounceTimer)
      submitting.value = true
      submitError.value = null
      orderResult.value = null
      try {
        const result = await api.createRestockOrder({
          items: items.value.map(({ sku, quantity }) => ({ sku, quantity }))
        })
        orderResult.value = result
        await fetchRecommendations()
      } catch (err) {
        submitError.value = err.response?.data?.detail || t('restocking.error')
      } finally {
        submitting.value = false
      }
    }

    onMounted(loadInitial)
    onBeforeUnmount(() => clearTimeout(debounceTimer))

    return {
      t,
      loading,
      error,
      budget,
      items,
      totalCost,
      remainingBudget,
      submitting,
      submitError,
      orderResult,
      sliderMax,
      fillPercent,
      longestLeadTime,
      money,
      unitMoney,
      placeOrder,
      translateProductName
    }
  }
}
</script>

<style scoped>
.budget-card {
  margin-bottom: 1.5rem;
  padding: 1.5rem;
}

.budget-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 1rem;
  margin-bottom: 1.25rem;
}

.budget-label {
  font-size: 0.875rem;
  font-weight: 600;
  color: #64748b;
  text-transform: uppercase;
  letter-spacing: 0.05em;
}

.budget-readout {
  font-size: 2.5rem;
  font-weight: 700;
  color: #0f172a;
  line-height: 1.2;
}

.place-order-btn {
  background: #3b82f6;
  color: white;
  border: none;
  border-radius: 8px;
  padding: 0.75rem 1.5rem;
  font-size: 0.938rem;
  font-weight: 600;
  cursor: pointer;
  transition: background 0.2s;
}

.place-order-btn:hover:not(:disabled) {
  background: #2563eb;
}

.place-order-btn:disabled {
  background: #cbd5e1;
  cursor: not-allowed;
}

/* Slider: the filled portion is drawn with a gradient driven by the --fill custom property */
.budget-slider {
  -webkit-appearance: none;
  appearance: none;
  width: 100%;
  height: 8px;
  border-radius: 4px;
  outline: none;
  cursor: pointer;
  background: linear-gradient(to right, #3b82f6 var(--fill), #e2e8f0 var(--fill));
}

.budget-slider::-webkit-slider-thumb {
  -webkit-appearance: none;
  appearance: none;
  width: 22px;
  height: 22px;
  border-radius: 50%;
  background: white;
  border: 3px solid #3b82f6;
  box-shadow: 0 1px 4px rgba(15, 23, 42, 0.25);
  transition: transform 0.15s;
}

.budget-slider::-moz-range-thumb {
  width: 16px;
  height: 16px;
  border-radius: 50%;
  background: white;
  border: 3px solid #3b82f6;
  box-shadow: 0 1px 4px rgba(15, 23, 42, 0.25);
}

.budget-slider:hover::-webkit-slider-thumb,
.budget-slider:focus-visible::-webkit-slider-thumb {
  transform: scale(1.1);
}

.budget-slider:focus-visible {
  outline: 2px solid #93c5fd;
  outline-offset: 4px;
}

.slider-scale {
  display: flex;
  justify-content: space-between;
  margin-top: 0.5rem;
  font-size: 0.813rem;
  color: #64748b;
}

.slider-hint {
  font-style: italic;
}

.success-banner {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 1rem;
  background: #d1fae5;
  border: 1px solid #10b981;
  color: #065f46;
  border-radius: 8px;
  padding: 0.875rem 1.25rem;
  margin-bottom: 1.5rem;
  font-weight: 500;
}

.banner-link {
  color: #065f46;
  font-weight: 700;
  text-decoration: underline;
  white-space: nowrap;
}

.submit-error {
  margin-bottom: 1.5rem;
}

.empty-state {
  padding: 2rem;
  text-align: center;
  color: #64748b;
}
</style>
