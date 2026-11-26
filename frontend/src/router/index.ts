import { createRouter, createWebHistory } from 'vue-router'

import ClosureDispatchView from '@/views/ClosureDispatchView.vue'
import Overview from '@/views/Overview.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    {
      path: '/parse_batch/closure/:batch',
      name: 'closure-dispatch',
      component: ClosureDispatchView,
      props: true,
    },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router
