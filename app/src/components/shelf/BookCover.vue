<script setup lang="ts">
import { computed } from 'vue'
import type { ShelfBook } from '@/api/shelf'
import mountain from './covers/mountain.svg'
import river from './covers/river.svg'
import city from './covers/city.svg'
import spring from './covers/spring.svg'
import space from './covers/space.svg'

const props = defineProps<{ book: ShelfBook; compact?: boolean }>()

// 接口的 coverTone 会随列表排序变化。优先匹配书名、题材，无对应图案时按作品 ID 选图。
const jackets = [
  { src: space, match: /星际|宇宙|星河|星球|星海|太空|失重|银河|科幻|赛博|机甲|末世|未来/ },
  { src: river, match: /海|潮|舟|帆|渡|航|渔|岛|鲸|深蓝|水乡/ },
  { src: mountain, match: /山|剑|峰|雪|关隘|边关|江湖|权谋|修真|仙侠|武侠|玄幻|历史|战争/ },
  { src: spring, match: /春|花|桃|柳|兰|庭院|古言|种田|言情|宫廷|田园|青春/ },
  { src: city, match: /城|街|巷|灯|楼|都市|现代|现实|民国|刑侦|悬疑|推理|异闻/ }
]
const title = computed(() => props.book.title.trim() || '未命名作品')
const jacket = computed(() => {
  const { id, genre } = props.book
  return jackets.find(({ match }) => match.test(title.value))
    ?? jackets.find(({ match }) => match.test(genre))
    ?? jackets[Array.from(id).reduce((n, char) => (n * 31 + char.charCodeAt(0)) >>> 0, 0) % jackets.length]
})

// 短书名保持一行，长书名预留两行。
const titleSize = computed(() => {
  const count = Array.from(title.value).length
  if (count <= 4) return '18cqw'
  if (count === 5) return '15cqw'
  if (count === 6) return '12.8cqw'
  return count <= 10 ? '14cqw' : '12cqw'
})
</script>

<template>
  <span class="book-jacket" aria-hidden="true" :data-compact="!!compact">
    <img :src="jacket.src" alt="" draggable="false" />
    <span v-if="!compact" class="jacket-title" :style="{ fontSize: titleSize }">{{ title }}</span>
  </span>
</template>

<style scoped>
.book-jacket {
  container-type: inline-size;
  display: block;
  position: relative;
  aspect-ratio: 3 / 4;
  overflow: hidden;
  isolation: isolate;
  border-radius: 3% 5% 5% 3% / 2% 3.5% 3.5% 2%;
  background: #244353;
  box-shadow: 0 1px 2px #162a3333, 0 5px 10px -4px #132c4147;
  user-select: none;
}
.book-jacket img {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
}
.book-jacket[data-compact="true"] img {
  transform: scale(1.3);
  transform-origin: center 95%;
}
.book-jacket::after {
  content: '';
  position: absolute;
  inset: 0;
  background: linear-gradient(90deg, #03132155, #fff3 2%, #0002 4%, #0004 5.5%, #fffdba26 7%, transparent 9%);
  box-shadow: inset 0 0 0 1px #071c2e26, inset -1px 1px 0 #fff2;
}
.jacket-title {
  position: absolute;
  inset: 23% 6% auto 10%;
  transform: translateY(-50%);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  color: #fff9df;
  font-family: 'Noto Serif SC Variable', var(--font-prose, 'Songti SC'), SimSun, serif;
  font-weight: 700;
  line-height: 1.28;
  letter-spacing: .045em;
  text-align: center;
  text-wrap: balance;
  white-space: normal;
  overflow-wrap: anywhere;
  text-shadow: 0 .045em .12em #0016214d;
}
</style>
