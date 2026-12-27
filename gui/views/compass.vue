<script setup>
import { ref, onBeforeUnmount, onMounted, inject, reactive } from "vue";
import { useAdversaryStore } from "@/stores/adversaryStore.js";
import { storeToRefs } from "pinia";
import { toast } from "bulma-toast";
import { useDialog } from "@/utils/dialog";

const $api = inject("$api");
const selectedAdversaryID = ref("");
const openModal = ref(false);
const card = ref(null);
useDialog(card, () => openModal.value, () => { openModal.value = false; });
const layerFile = ref(null);
const adversaryCreated = reactive({
  name: "",
  response: "",
  unmatched_techniques: [],
});
const adversaryStore = useAdversaryStore();

const { adversaries, adversariesError } = storeToRefs(adversaryStore);
let isLeft = false;

// The server may only be starting: without the list the page asks again every five seconds. Magma says the first time that it failed
async function readAdversaries(isAgain = false) {
  if (isLeft) return;
  await adversaryStore.getAdversaries($api, { isSilent: isAgain });
  if (adversariesError.value) setTimeout(() => readAdversaries(true), 5000);
}

onMounted(() => readAdversaries());
onBeforeUnmount(() => { isLeft = true; });

function downloadObjectAsJson(data) {
  let exportName = "layer";
  let dataStr = `data:text/json;charset=utf-8,${encodeURIComponent(
    JSON.stringify(data, null, 2)
  )}`;
  let downloadAnchorNode = document.createElement("a");
  downloadAnchorNode.setAttribute("href", dataStr);
  downloadAnchorNode.setAttribute("download", `${exportName}.json`);
  document.body.appendChild(downloadAnchorNode); // required for firefox
  downloadAnchorNode.click();
  downloadAnchorNode.remove();
}
function showFailure(error, text) {
  toast({
    message: document.createTextNode(error.response?.data?.error || text),
    type: "is-danger",
    position: "bottom-right",
    dismissible: true,
    pauseOnHover: true,
    duration: 10000,
  });
  console.error(error);
}

const isGenerating = ref(false);
const generateLayer = async () => {
  if (isGenerating.value) return;
  isGenerating.value = true;
  const payload = selectedAdversaryID.value
    ? {
        index: "adversary",
        adversary_id: selectedAdversaryID.value,
      }
    : { index: "all" };
  try {
    const res = await $api.post("/api/v2/plugins/compass/layer", payload);
    downloadObjectAsJson(res.data);
  } catch (error) {
    showFailure(error, "The layer file could not be made.");
  } finally {
    isGenerating.value = false;
  }
};

const uploadAdversaryLayer = async (e) => {
  if (!e?.files?.length) return;

  let formData = new FormData();
  formData.append("file", e.files[0]);
  e.value = ""; // else the browser says nothing when the same file is chosen again
  try {
    const res = await $api.post("/api/v2/plugins/compass/adversary", formData);
    const data = res.data;
    adversaryCreated.name = data.name;
    adversaryCreated.response = data.description;
    adversaryCreated.unmatched_techniques = data.unmatched_techniques.map(
      (item) => {
        return { technique_id: item.technique_id, tactic: item.tactic };
      }
    );
    openModal.value = true;
  } catch (error) {
    showFailure(error, "The layer file could not be uploaded.");
  }
};
</script>

<template lang="pug">

.content
  h2 Compass
p
  | Generate a layer file for any adversary, which you can overlay on the matrix below 
  b OR 
  | Create an adversary in the matrix, then upload the layer file to generate an adversary to use in an operation
hr
.content
  .is-flex.is-flex-direction-row.is-flex-wrap-wrap.mb-4
    .is-flex.is-flex-direction-column
      label.pb-2.is-size-6(for="layer-selection-adversary") Generate Layer
      .is-flex.is-flex-direction-row
        .field.has-addons
          .control
            #layerSelectionAdversary.select.is-small
              select#layer-selection-adversary(v-model="selectedAdversaryID")
                option(value="", selected) Select an Adversary (All)
                option(v-for="adv in adversaries", :value="adv.adversary_id") {{ adv.name }}
          .control
            label(for="generateLayer")
              button#generateLayer.button.is-primary.is-small(type="button", @click="generateLayer", :disabled="isGenerating")
                span.icon
                  font-awesome-icon(icon="fas fa-download")
                span.has-tooltip-multiline.has-tooltip-bottom(v-tooltip="'In the Navigator, select Open Existing Layer -> Upload from local -> and upload the generated layer file.'") Generate Layer
    .is-flex.is-flex-direction-column.ml-6
      label.pb-2.is-size-6 Generate Adversary
      .is-flex.is-flex-direction-row
        input#generateAdversary(ref="layerFile", type="file", @change="uploadAdversaryLayer($event.target)", hidden)
        button.button.is-primary.is-small(type="button", @click="layerFile.click()")
          span.icon
            font-awesome-icon(icon="fas fa-upload")
          span.has-tooltip-multiline.has-tooltip-bottom(v-tooltip="'Select techniques in the ATT&CK matrix below -> download the layer as json -> then upload the Adversary layer file here. You can now use the Adversary profile in Caldera, under the name given the layer file.'")
            | Create Operation
div
  iframe.frame(src="https://mitre-attack.github.io/attack-navigator/enterprise/")
template(v-if="openModal")
  .modal.is-active
    .modal-background(@click="openModal = false")
    .modal-card(ref="card" role="dialog" aria-modal="true" aria-label="Adversary Created")
      header.modal-card-head
        p.modal-card-title Adversary Created
      section.modal-card-body
        h3 {{ adversaryCreated.name }}
        p.mb-4 {{ adversaryCreated.response }}
        div
          table.table.is-striped
            thead
              tr
                th#missing-abilities-tactic.has-text-grey Tactic
                th#missing-abilities-technique.has-text-grey Technique ID
            tbody#missing-abilities-body
              // Pug iteration for unmatched techniques
              tr(v-for="(item, index) in adversaryCreated.unmatched_techniques", :key="index")
                td {{item.tactic}}
                td {{item.technique_id}}
          p.has-text-centered An adversary is only as good as its abilities. APT layers will cover the same tactics and techniques. Procedures that accurately represent an APT only come from proper curation of an adversary.
      footer.modal-card-foot
        nav.level
          .level-left
          .level-right
            .level-item
              button.button.is-small(@click="openModal = false") Close
</template>

<style scoped>
.frame {
  display: flex;
  width: 100%;
  border-radius: 5px;
  overflow: auto;
  height: var(--size-frame);
  border: 2px solid #666666;
}

/* A name can be long, without a space. The id of a technique keeps its room beside it. */
.modal-card-body :is(h3, p, td:first-child) {
  overflow-wrap: anywhere;
}
</style>
