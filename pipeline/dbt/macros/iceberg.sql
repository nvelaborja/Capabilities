{#
  Building on the lakehouse (target `lakehouse`, ADR 0055): staging and marts as Iceberg tables in the Polaris catalog,
  attached to DuckDB as `lake`. The local target (the default) never uses these.
#}

{# On the lakehouse, each layer is its own namespace, named after the model's folder (staging, marts). It isn't set as a
   custom schema in dbt_project.yml: dbt-duckdb would prefix it with the target's (#754), and dagster-dbt would put it
   in every asset's key, locally too. Locally, everything stays where it always was: the warehouse's main schema. #}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {%- if target.name == 'lakehouse' and node.resource_type == 'model' -%}
        {{ node.fqn[1] }}
    {%- else -%}
        {{ custom_schema_name | trim if custom_schema_name else target.schema }}
    {%- endif -%}
{%- endmacro %}

{#
  A model as an Iceberg table, lake.<layer>.<model>, with a DuckDB view of the same name over it.

  The table is what every engine reads, so it holds only types every engine reads: JSON as text (Iceberg has no JSON
  type) and geometries as WKB bytes. DuckDB can write Iceberg's format 3 geometry, but in November 2026 neither Spark 4.1
  nor PyIceberg 0.12 could read it. The view gives them their types back, so `ref()` gives the next model exactly what
  the local build's views give it, and the models don't change.

  dbt's table materialization builds a new table and renames it over the old one in one transaction, which DuckDB can't
  commit to a REST catalog ("mixes table updates with rename/drop requests"). So the table is dropped and created again,
  each in its own commit. Replacing its rows instead would keep its history, but DuckDB deletes by adding position-delete
  files and keeps every old data file live: each build would add a full copy. A model's history is its inputs' history:
  the raw tables keep their snapshots, the manifest names them, and the model is rebuilt from them.

  With `artifact: true`, the model is also written to the build's graph/ directory as <model>.parquet, as the local
  target's external materialization writes it (ADR 0038): an empty table as one row of nulls, so its columns keep their
  types.
#}
{% materialization iceberg_table, adapter='duckdb' %}
  {%- set view_relation = this.incorporate(type='view') -%}
  {%- set table_relation = api.Relation.create(database='lake', schema=this.schema, identifier=this.identifier,
                                               type='table') -%}
  {%- set existing = adapter.get_relation(database='lake', schema=this.schema, identifier=this.identifier) -%}
  {%- set columns = adapter.get_column_schema_from_query('select * from (' ~ sql ~ ') limit 0') -%}
  {%- set json_columns = columns | selectattr('dtype', 'equalto', 'JSON') | map(attribute='name') | list -%}
  {%- set geometry_columns = [] -%}
  {%- for column in columns if column.dtype.upper().startswith('GEOMETRY') -%}
    {%- do geometry_columns.append(column.name) -%}
  {%- endfor -%}

  {{ run_hooks(pre_hooks) }}

  {%- set stored_sql = iceberg_replace(sql, json_columns, '::varchar', geometry_columns, 'wkb') -%}
  {%- if existing is not none -%}
    {% call statement('drop') %} drop table {{ table_relation }} {% endcall %}
    {{ adapter.commit() }}
  {%- endif -%}
  {% call statement('main') %}
    create table {{ table_relation }} as {{ stored_sql }}
  {% endcall %}
  {{ adapter.commit() }}

  {% call statement('view') %}
    create or replace view {{ view_relation }} as
    {{ iceberg_replace('select * from ' ~ table_relation, json_columns, '::json', geometry_columns, 'geometry') }}
  {% endcall %}
  {{ adapter.commit() }}

  {%- if config.get('artifact', false) -%}
    {{ iceberg_write_artifact(view_relation) }}
  {%- endif -%}

  {{ run_hooks(post_hooks) }}
  {{ return({'relations': [view_relation]}) }}
{% endmaterialization %}


{# The query with its JSON columns cast (to text, or back to JSON) and its geometries as WKB or back to geometries. #}
{% macro iceberg_replace(sql, json_columns, json_cast, geometry_columns, geometry_as) -%}
  {%- set replaced = [] -%}
  {%- for column in json_columns -%}
    {%- do replaced.append(adapter.quote(column) ~ json_cast ~ ' as ' ~ adapter.quote(column)) -%}
  {%- endfor -%}
  {%- for column in geometry_columns -%}
    {%- if geometry_as == 'wkb' -%}
      {%- do replaced.append('st_aswkb(' ~ adapter.quote(column) ~ ')::blob as ' ~ adapter.quote(column)) -%}
    {%- else -%}
      {%- do replaced.append(adapter.quote(column) ~ '::geometry as ' ~ adapter.quote(column)) -%}
    {%- endif -%}
  {%- endfor -%}
  {%- if replaced -%}
    select * replace ({{ replaced | join(', ') }}) from ({{ sql }})
  {%- else -%}
    {{ sql }}
  {%- endif -%}
{%- endmacro %}


{% macro iceberg_write_artifact(relation) -%}
  {%- set location = adapter.external_root() ~ '/' ~ relation.identifier ~ '.parquet' -%}
  {%- set export = '__artifact_' ~ relation.identifier -%}
  {% call statement('artifact') %}
    create or replace temp table {{ export }} as select * from {{ relation }};
  {% endcall %}
  {%- set rows = run_query('select count(*) from ' ~ export)[0][0] -%}
  {% call statement('artifact_write') %}
    {% if rows == 0 -%}
      insert into {{ export }} default values;
    {%- endif %}
    copy {{ export }} to '{{ location }}' (format parquet);
    drop table {{ export }};
  {% endcall %}
{%- endmacro %}
