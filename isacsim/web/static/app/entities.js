/* 参与实体表与低空面板上下文（docs/17 §U9）。 */
import { updateEntities } from "../panels/entities.js";

export function createEntitiesView(ctx) {
  const { getState, getSelected, setSelected, getSelectedUav, setSelectedUav,
          getHistory, getReplay, draw, updateLowaltPanel } = ctx;

      function lowaltContext() {
      return {
        selectedUav: getSelectedUav(), history: getHistory(), replay: getReplay(),
        onSelectUav: (id) => {
          setSelectedUav(id);
          draw();
          updateLowaltPanel(getState(), lowaltContext());
        },
      };
    }

      function renderEntities(s) {
      updateEntities(s, {
        selected: getSelected(),
        selectedUav: getSelectedUav(),
        onPickVehicle: (id) => { setSelected(id); draw(); },
        onPickUav: (id) => { setSelectedUav(id); draw(); updateLowaltPanel(getState(), lowaltContext()); },
      });
    }

  return { lowaltContext, renderEntities };
}
